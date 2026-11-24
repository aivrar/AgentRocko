"""Paired remote-node trust, attestation, and H2-bound execution authority.

This module deliberately does not implement a network transport. A mutually
authenticated transport supplies proofs through ``RemoteNodeAuthenticator``;
AR remains the trust, placement-admission, fencing, and cleanup authority.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
import stat
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

from .bounded_json import loads_bounded_json
from .global_resource_broker import GlobalResourceBroker
from .global_resource_contracts import GlobalResourceLeaseReceipt, GlobalResourceRequest
from .operation_debug_log import OperationDebugLog
from .resource_contracts import ResourceVector


REMOTE_NODE_SCHEMA_VERSION = 1
REMOTE_NODE_PROTOCOL_VERSION = 1
MAX_REMOTE_NODE_JSON_BYTES = 512 * 1024
MAX_REMOTE_PROOF_BYTES = 64 * 1024
MAX_REMOTE_CAPABILITIES = 256
MAX_REMOTE_ROLES = 64
MAX_REMOTE_DATA_CLASSES = 64
MAX_REMOTE_ATTESTATION_TTL_NS = 15 * 60 * 1_000_000_000
REMOTE_NODE_HEALTH = ("ready", "degraded", "draining")
REMOTE_ASSIGNMENT_STATUSES = (
    "active",
    "cleanup_required",
    "completed",
    "abandoned",
)
REMOTE_COMPLETION_STATUSES = ("succeeded", "failed", "cancelled")

_ID = re.compile(r"\A[A-Za-z0-9][A-Za-z0-9._:/-]{0,255}\Z")
_SHA256 = re.compile(r"\A[0-9a-f]{64}\Z")


class RemoteNodeError(RuntimeError):
    """Base remote-node authority failure."""


class RemoteNodeConflict(RemoteNodeError):
    """An immutable remote-node identity was reused with different input."""


class RemoteNodeUnavailable(RemoteNodeError):
    """A node is not currently eligible for a requested bounded assignment."""


class RemoteNodeAuthenticator(Protocol):
    """Transport-supplied identity proof verifier; AR stores no pairing secret."""

    def verify_attestation(
        self,
        *,
        node_id: str,
        statement: bytes,
        proof: bytes,
        expected_identity_sha256: str,
        expected_transport_peer_sha256: str,
    ) -> bool: ...

    def verify_completion(
        self,
        *,
        node_id: str,
        statement: bytes,
        proof: bytes,
        expected_identity_sha256: str,
        expected_transport_peer_sha256: str,
    ) -> bool: ...


def _canonical_json(value: Any) -> bytes:
    try:
        encoded = json.dumps(
            value,
            ensure_ascii=False,
            allow_nan=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
    except (TypeError, ValueError) as exc:
        raise ValueError("remote-node value must be finite JSON") from exc
    if len(encoded) > MAX_REMOTE_NODE_JSON_BYTES:
        raise ValueError("remote-node record exceeds its byte bound")
    return encoded


def _hash(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def _identifier(value: Any, field: str) -> str:
    if not isinstance(value, str) or _ID.fullmatch(value) is None:
        raise ValueError(f"{field} must be a bounded opaque identifier")
    return value


def _digest(value: Any, field: str) -> str:
    if not isinstance(value, str) or _SHA256.fullmatch(value) is None:
        raise ValueError(f"{field} must be lowercase SHA-256")
    return value


def _positive(value: Any, field: str, *, maximum: int | None = None) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValueError(f"{field} must be a positive integer")
    if maximum is not None and value > maximum:
        raise ValueError(f"{field} exceeds its bound")
    return value


def _strict(value: Any, field: str, fields: Sequence[str]) -> dict[str, Any]:
    if not isinstance(value, Mapping) or any(not isinstance(key, str) for key in value):
        raise TypeError(f"{field} must be an object")
    if frozenset(value) != frozenset(fields):
        raise ValueError(f"{field} fields differ")
    return {name: value[name] for name in fields}


def _identifiers(value: Any, field: str, *, maximum: int) -> tuple[str, ...]:
    if isinstance(value, (str, bytes, bytearray)) or not isinstance(value, Sequence):
        raise TypeError(f"{field} must be an array")
    result = tuple(sorted(_identifier(item, field) for item in value))
    if not result or len(result) > maximum or len(result) != len(set(result)):
        raise ValueError(f"{field} is empty, oversized, or duplicated")
    return result


def _resource_at_most(actual: ResourceVector, ceiling: ResourceVector) -> bool:
    scalar = (
        "cpu_millicores",
        "ram_bytes",
        "process_slots",
        "io_read_bytes_per_second",
        "io_write_bytes_per_second",
        "network_receive_bytes_per_second",
        "network_send_bytes_per_second",
    )
    if any(getattr(actual, field) > getattr(ceiling, field) for field in scalar):
        return False
    for actual_map, ceiling_map in (
        (actual.vram_bytes_by_device, ceiling.vram_bytes_by_device),
        (actual.provider_slots_by_provider, ceiling.provider_slots_by_provider),
    ):
        if any(amount > ceiling_map.get(key, 0) for key, amount in actual_map.items()):
            return False
    return True


def remote_provider_id(node_id: str) -> str:
    """Return the H2 provider-slot dimension for one paired node."""

    normalized = _identifier(node_id, "node_id")
    provider = f"remote.node.{normalized}"
    if len(provider) > 256:
        raise ValueError("remote provider identity exceeds its bound")
    return provider


@dataclass(frozen=True)
class RemoteNodeTrustPolicy:
    schema_version: int
    node_id: str
    expected_identity_sha256: str
    expected_transport_peer_sha256: str
    allowed_capabilities: tuple[str, ...]
    allowed_roles: tuple[str, ...]
    allowed_data_classes: tuple[str, ...]
    capacity_ceiling: ResourceVector
    max_concurrent_assignments: int
    max_attestation_ttl_ns: int
    operator_id: str
    paired_at_ns: int

    def __post_init__(self) -> None:
        if self.schema_version != REMOTE_NODE_SCHEMA_VERSION:
            raise ValueError("remote-node schema version is unsupported")
        _identifier(self.node_id, "node_id")
        _digest(self.expected_identity_sha256, "expected_identity_sha256")
        _digest(self.expected_transport_peer_sha256, "expected_transport_peer_sha256")
        object.__setattr__(
            self,
            "allowed_capabilities",
            _identifiers(
                self.allowed_capabilities,
                "allowed_capabilities",
                maximum=MAX_REMOTE_CAPABILITIES,
            ),
        )
        object.__setattr__(
            self,
            "allowed_roles",
            _identifiers(self.allowed_roles, "allowed_roles", maximum=MAX_REMOTE_ROLES),
        )
        object.__setattr__(
            self,
            "allowed_data_classes",
            _identifiers(
                self.allowed_data_classes,
                "allowed_data_classes",
                maximum=MAX_REMOTE_DATA_CLASSES,
            ),
        )
        if not isinstance(self.capacity_ceiling, ResourceVector):
            object.__setattr__(
                self,
                "capacity_ceiling",
                ResourceVector.from_dict(self.capacity_ceiling),
            )
        _positive(self.max_concurrent_assignments, "max_concurrent_assignments", maximum=1024)
        _positive(
            self.max_attestation_ttl_ns,
            "max_attestation_ttl_ns",
            maximum=MAX_REMOTE_ATTESTATION_TTL_NS,
        )
        _identifier(self.operator_id, "operator_id")
        _positive(self.paired_at_ns, "paired_at_ns")

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "node_id": self.node_id,
            "expected_identity_sha256": self.expected_identity_sha256,
            "expected_transport_peer_sha256": self.expected_transport_peer_sha256,
            "allowed_capabilities": list(self.allowed_capabilities),
            "allowed_roles": list(self.allowed_roles),
            "allowed_data_classes": list(self.allowed_data_classes),
            "capacity_ceiling": self.capacity_ceiling.as_dict(),
            "max_concurrent_assignments": self.max_concurrent_assignments,
            "max_attestation_ttl_ns": self.max_attestation_ttl_ns,
            "operator_id": self.operator_id,
            "paired_at_ns": self.paired_at_ns,
        }

    @classmethod
    def from_dict(cls, value: Any) -> "RemoteNodeTrustPolicy":
        fields = _strict(value, "remote-node policy", cls.__dataclass_fields__)
        return cls(
            **{
                **fields,
                "allowed_capabilities": tuple(fields["allowed_capabilities"]),
                "allowed_roles": tuple(fields["allowed_roles"]),
                "allowed_data_classes": tuple(fields["allowed_data_classes"]),
                "capacity_ceiling": ResourceVector.from_dict(fields["capacity_ceiling"]),
            }
        )


@dataclass(frozen=True)
class RemoteNodeAttestation:
    schema_version: int
    protocol_version: int
    node_id: str
    sequence: int
    node_build_id: str
    identity_sha256: str
    transport_peer_sha256: str
    capabilities: tuple[str, ...]
    roles: tuple[str, ...]
    capacity: ResourceVector
    health: str
    nonce: str
    observed_at_ns: int
    expires_at_ns: int

    def __post_init__(self) -> None:
        if self.schema_version != REMOTE_NODE_SCHEMA_VERSION:
            raise ValueError("remote-node schema version is unsupported")
        if self.protocol_version != REMOTE_NODE_PROTOCOL_VERSION:
            raise ValueError("remote-node protocol version is unsupported")
        _identifier(self.node_id, "node_id")
        _positive(self.sequence, "sequence")
        _identifier(self.node_build_id, "node_build_id")
        _digest(self.identity_sha256, "identity_sha256")
        _digest(self.transport_peer_sha256, "transport_peer_sha256")
        object.__setattr__(
            self,
            "capabilities",
            _identifiers(self.capabilities, "capabilities", maximum=MAX_REMOTE_CAPABILITIES),
        )
        object.__setattr__(
            self,
            "roles",
            _identifiers(self.roles, "roles", maximum=MAX_REMOTE_ROLES),
        )
        if not isinstance(self.capacity, ResourceVector):
            object.__setattr__(self, "capacity", ResourceVector.from_dict(self.capacity))
        if self.health not in REMOTE_NODE_HEALTH:
            raise ValueError("remote-node health is unsupported")
        _identifier(self.nonce, "nonce")
        _positive(self.observed_at_ns, "observed_at_ns")
        _positive(self.expires_at_ns, "expires_at_ns")
        if self.expires_at_ns <= self.observed_at_ns:
            raise ValueError("attestation expiry must follow observation")

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "protocol_version": self.protocol_version,
            "node_id": self.node_id,
            "sequence": self.sequence,
            "node_build_id": self.node_build_id,
            "identity_sha256": self.identity_sha256,
            "transport_peer_sha256": self.transport_peer_sha256,
            "capabilities": list(self.capabilities),
            "roles": list(self.roles),
            "capacity": self.capacity.as_dict(),
            "health": self.health,
            "nonce": self.nonce,
            "observed_at_ns": self.observed_at_ns,
            "expires_at_ns": self.expires_at_ns,
        }

    def to_json(self) -> bytes:
        return _canonical_json(self.as_dict())

    @classmethod
    def from_dict(cls, value: Any) -> "RemoteNodeAttestation":
        fields = _strict(value, "remote-node attestation", cls.__dataclass_fields__)
        return cls(
            **{
                **fields,
                "capabilities": tuple(fields["capabilities"]),
                "roles": tuple(fields["roles"]),
                "capacity": ResourceVector.from_dict(fields["capacity"]),
            }
        )


@dataclass(frozen=True)
class RemoteWorkRequest:
    schema_version: int
    request_id: str
    node_id: str
    operation_id: str
    workload_id: str
    capability: str
    role: str
    data_class: str
    input_sha256: str
    submitted_at_ns: int
    deadline_at_ns: int

    def __post_init__(self) -> None:
        if self.schema_version != REMOTE_NODE_SCHEMA_VERSION:
            raise ValueError("remote-node schema version is unsupported")
        for field in (
            "request_id",
            "node_id",
            "operation_id",
            "workload_id",
            "capability",
            "role",
            "data_class",
        ):
            _identifier(getattr(self, field), field)
        _digest(self.input_sha256, "input_sha256")
        _positive(self.submitted_at_ns, "submitted_at_ns")
        _positive(self.deadline_at_ns, "deadline_at_ns")
        if self.deadline_at_ns <= self.submitted_at_ns:
            raise ValueError("deadline_at_ns must follow submitted_at_ns")

    def as_dict(self) -> dict[str, Any]:
        return {field: getattr(self, field) for field in self.__dataclass_fields__}

    def to_json(self) -> bytes:
        return _canonical_json(self.as_dict())

    @classmethod
    def from_dict(cls, value: Any) -> "RemoteWorkRequest":
        return cls(**_strict(value, "remote work request", cls.__dataclass_fields__))


@dataclass(frozen=True)
class RemoteAssignment:
    schema_version: int
    assignment_id: str
    request: RemoteWorkRequest
    status: str
    fencing_token: int
    attestation_sequence: int
    global_lease_id: str
    global_fencing_token: int
    created_at_ns: int
    terminal_at_ns: int | None
    terminal_reason: str | None

    def __post_init__(self) -> None:
        if self.schema_version != REMOTE_NODE_SCHEMA_VERSION:
            raise ValueError("remote-node schema version is unsupported")
        _identifier(self.assignment_id, "assignment_id")
        if not isinstance(self.request, RemoteWorkRequest):
            raise TypeError("request must be a RemoteWorkRequest")
        if self.status not in REMOTE_ASSIGNMENT_STATUSES:
            raise ValueError("remote assignment status is unsupported")
        _positive(self.fencing_token, "fencing_token")
        _positive(self.attestation_sequence, "attestation_sequence")
        _identifier(self.global_lease_id, "global_lease_id")
        _positive(self.global_fencing_token, "global_fencing_token")
        _positive(self.created_at_ns, "created_at_ns")
        terminal = self.status in {"completed", "abandoned"}
        if terminal != (self.terminal_at_ns is not None and self.terminal_reason is not None):
            raise ValueError("remote assignment terminal fields are inconsistent")
        if self.terminal_at_ns is not None:
            _positive(self.terminal_at_ns, "terminal_at_ns")
        if self.terminal_reason is not None and (
            not isinstance(self.terminal_reason, str)
            or not self.terminal_reason
            or len(self.terminal_reason) > 512
        ):
            raise ValueError("terminal_reason is outside its bound")

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "assignment_id": self.assignment_id,
            "request": self.request.as_dict(),
            "status": self.status,
            "fencing_token": self.fencing_token,
            "attestation_sequence": self.attestation_sequence,
            "global_lease_id": self.global_lease_id,
            "global_fencing_token": self.global_fencing_token,
            "created_at_ns": self.created_at_ns,
            "terminal_at_ns": self.terminal_at_ns,
            "terminal_reason": self.terminal_reason,
        }

    @classmethod
    def from_dict(cls, value: Any) -> "RemoteAssignment":
        fields = _strict(value, "remote assignment", cls.__dataclass_fields__)
        return cls(**{**fields, "request": RemoteWorkRequest.from_dict(fields["request"])})


@dataclass(frozen=True)
class RemoteCompletionReceipt:
    schema_version: int
    assignment_id: str
    node_id: str
    fencing_token: int
    attestation_sequence: int
    status: str
    output_sha256: str | None
    evidence_sha256: str
    started_at_ns: int
    completed_at_ns: int

    def __post_init__(self) -> None:
        if self.schema_version != REMOTE_NODE_SCHEMA_VERSION:
            raise ValueError("remote-node schema version is unsupported")
        _identifier(self.assignment_id, "assignment_id")
        _identifier(self.node_id, "node_id")
        _positive(self.fencing_token, "fencing_token")
        _positive(self.attestation_sequence, "attestation_sequence")
        if self.status not in REMOTE_COMPLETION_STATUSES:
            raise ValueError("remote completion status is unsupported")
        if self.output_sha256 is not None:
            _digest(self.output_sha256, "output_sha256")
        if self.status == "succeeded" and self.output_sha256 is None:
            raise ValueError("successful remote completion requires an output hash")
        _digest(self.evidence_sha256, "evidence_sha256")
        _positive(self.started_at_ns, "started_at_ns")
        _positive(self.completed_at_ns, "completed_at_ns")
        if self.completed_at_ns < self.started_at_ns:
            raise ValueError("remote completion precedes its start")

    def as_dict(self) -> dict[str, Any]:
        return {field: getattr(self, field) for field in self.__dataclass_fields__}

    def to_json(self) -> bytes:
        return _canonical_json(self.as_dict())

    @classmethod
    def from_dict(cls, value: Any) -> "RemoteCompletionReceipt":
        return cls(**_strict(value, "remote completion receipt", cls.__dataclass_fields__))


@dataclass(frozen=True)
class RemoteNodeLease:
    assignment: RemoteAssignment
    global_receipt: GlobalResourceLeaseReceipt
    replayed: bool

    def __post_init__(self) -> None:
        if not isinstance(self.assignment, RemoteAssignment):
            raise TypeError("assignment must be a RemoteAssignment")
        if not isinstance(self.global_receipt, GlobalResourceLeaseReceipt):
            raise TypeError("global_receipt must be a GlobalResourceLeaseReceipt")
        if not isinstance(self.replayed, bool):
            raise TypeError("replayed must be a boolean")


class RemoteNodeAuthority:
    """Durable pairing, attestation, slot, fencing, and completion authority."""

    def __init__(
        self,
        database_path: str | Path,
        *,
        operation_log: OperationDebugLog | None = None,
    ) -> None:
        self.database_path = Path(os.path.abspath(os.fspath(database_path)))
        if operation_log is not None and not isinstance(operation_log, OperationDebugLog):
            raise TypeError("operation_log must be an OperationDebugLog or null")
        self.operation_log = operation_log
        self._prepare_path()
        connection = self._connect()
        try:
            connection.executescript(
                """
                BEGIN IMMEDIATE;
                CREATE TABLE IF NOT EXISTS remote_meta (
                    singleton INTEGER PRIMARY KEY CHECK(singleton=1),
                    next_fencing_token INTEGER NOT NULL
                ) STRICT;
                INSERT OR IGNORE INTO remote_meta(singleton,next_fencing_token)
                VALUES(1,1);
                CREATE TABLE IF NOT EXISTS remote_nodes (
                    node_id TEXT PRIMARY KEY,
                    status TEXT NOT NULL CHECK(status IN ('paired','revoked')),
                    revision INTEGER NOT NULL,
                    policy_json BLOB NOT NULL,
                    policy_sha256 TEXT NOT NULL,
                    attestation_json BLOB,
                    attestation_sha256 TEXT,
                    attestation_proof_sha256 TEXT
                ) STRICT;
                CREATE TABLE IF NOT EXISTS remote_assignments (
                    assignment_id TEXT PRIMARY KEY,
                    request_id TEXT NOT NULL UNIQUE,
                    request_sha256 TEXT NOT NULL,
                    record_json BLOB NOT NULL,
                    record_sha256 TEXT NOT NULL,
                    global_receipt_json BLOB NOT NULL,
                    global_receipt_sha256 TEXT NOT NULL,
                    completion_json BLOB,
                    completion_sha256 TEXT,
                    completion_proof_sha256 TEXT
                ) STRICT;
                CREATE TABLE IF NOT EXISTS remote_transitions (
                    sequence INTEGER PRIMARY KEY AUTOINCREMENT,
                    node_id TEXT NOT NULL,
                    assignment_id TEXT,
                    event_type TEXT NOT NULL,
                    observed_at_ns INTEGER NOT NULL,
                    evidence_sha256 TEXT
                ) STRICT;
                COMMIT;
                """
            )
        except BaseException:
            if connection.in_transaction:
                connection.rollback()
            raise
        finally:
            connection.close()
        if os.name != "nt":
            os.chmod(self.database_path, 0o600)

    def _prepare_path(self) -> None:
        self.database_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        parent_mode = self.database_path.parent.lstat().st_mode
        if stat.S_ISLNK(parent_mode) or not stat.S_ISDIR(parent_mode):
            raise RemoteNodeError("remote-node database parent must be a real directory")
        if self.database_path.exists() or self.database_path.is_symlink():
            mode = self.database_path.lstat().st_mode
            if stat.S_ISLNK(mode) or not stat.S_ISREG(mode):
                raise RemoteNodeError("remote-node database must be a regular file")

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.database_path, timeout=5, isolation_level=None)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA busy_timeout=5000")
        if str(connection.execute("PRAGMA journal_mode=DELETE").fetchone()[0]).lower() != "delete":
            connection.close()
            raise RemoteNodeError("remote-node database must use DELETE journal mode")
        connection.execute("PRAGMA synchronous=FULL")
        connection.execute("PRAGMA trusted_schema=OFF")
        return connection

    def _log(
        self,
        event_type: str,
        message: str,
        *,
        node_id: str,
        assignment_id: str | None = None,
        outcome: str,
        details: Mapping[str, Any] | None = None,
        level: str = "INFO",
    ) -> None:
        if self.operation_log is None:
            return
        correlation = {"node_id": node_id}
        if assignment_id is not None:
            correlation["assignment_id"] = assignment_id
        self.operation_log.emit(
            level=level,
            event_type=event_type,
            component="remote_node.authority",
            message=message,
            correlation=correlation,
            details=details,
            outcome=outcome,
            durable=True,
        )

    @staticmethod
    def _policy(row: sqlite3.Row) -> RemoteNodeTrustPolicy:
        raw = bytes(row["policy_json"])
        if _hash(raw) != row["policy_sha256"]:
            raise RemoteNodeError("remote-node policy hash mismatch")
        policy = RemoteNodeTrustPolicy.from_dict(
            loads_bounded_json(raw, max_bytes=MAX_REMOTE_NODE_JSON_BYTES)
        )
        if policy.node_id != row["node_id"] or _canonical_json(policy.as_dict()) != raw:
            raise RemoteNodeError("remote-node policy columns or encoding differ")
        return policy

    @staticmethod
    def _attestation(row: sqlite3.Row) -> RemoteNodeAttestation | None:
        if row["attestation_json"] is None:
            return None
        raw = bytes(row["attestation_json"])
        if _hash(raw) != row["attestation_sha256"]:
            raise RemoteNodeError("remote-node attestation hash mismatch")
        value = loads_bounded_json(raw, max_bytes=MAX_REMOTE_NODE_JSON_BYTES)
        attestation = RemoteNodeAttestation.from_dict(value)
        if attestation.node_id != row["node_id"] or attestation.to_json() != raw:
            raise RemoteNodeError("remote-node attestation columns or encoding differ")
        _digest(row["attestation_proof_sha256"], "attestation_proof_sha256")
        return attestation

    @staticmethod
    def _assignment(row: sqlite3.Row) -> tuple[RemoteAssignment, GlobalResourceLeaseReceipt]:
        raw = bytes(row["record_json"])
        global_raw = bytes(row["global_receipt_json"])
        if _hash(raw) != row["record_sha256"] or _hash(global_raw) != row["global_receipt_sha256"]:
            raise RemoteNodeError("remote assignment or H2 receipt hash mismatch")
        assignment = RemoteAssignment.from_dict(
            loads_bounded_json(raw, max_bytes=MAX_REMOTE_NODE_JSON_BYTES)
        )
        receipt = GlobalResourceLeaseReceipt.from_json(global_raw)
        if (
            assignment.assignment_id != row["assignment_id"]
            or assignment.request.request_id != row["request_id"]
            or _hash(assignment.request.to_json()) != row["request_sha256"]
            or assignment.global_lease_id != receipt.lease_id
            or assignment.global_fencing_token != receipt.fencing_token
            or _canonical_json(assignment.as_dict()) != raw
            or receipt.to_json() != global_raw
        ):
            raise RemoteNodeError("remote assignment columns or encoding differ")
        return assignment, receipt

    @staticmethod
    def _proof(value: bytes) -> bytes:
        if not isinstance(value, bytes) or not 1 <= len(value) <= MAX_REMOTE_PROOF_BYTES:
            raise ValueError("remote proof is outside its byte bound")
        return value

    def pair(self, policy: RemoteNodeTrustPolicy) -> None:
        if not isinstance(policy, RemoteNodeTrustPolicy):
            raise TypeError("policy must be a RemoteNodeTrustPolicy")
        raw = _canonical_json(policy.as_dict())
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            existing = connection.execute(
                "SELECT * FROM remote_nodes WHERE node_id=?", (policy.node_id,)
            ).fetchone()
            if existing is not None:
                observed = self._policy(existing)
                if observed != policy or existing["status"] != "paired":
                    raise RemoteNodeConflict("remote-node identity is already paired differently")
                connection.commit()
                return
            connection.execute(
                "INSERT INTO remote_nodes "
                "(node_id,status,revision,policy_json,policy_sha256) VALUES (?,'paired',1,?,?)",
                (policy.node_id, raw, _hash(raw)),
            )
            connection.execute(
                "INSERT INTO remote_transitions "
                "(node_id,assignment_id,event_type,observed_at_ns,evidence_sha256) "
                "VALUES (?,NULL,'paired',?,?)",
                (policy.node_id, policy.paired_at_ns, _hash(raw)),
            )
            connection.commit()
        except BaseException:
            if connection.in_transaction:
                connection.rollback()
            raise
        finally:
            connection.close()
        self._log(
            "remote_node.paired",
            "Remote node paired with exact public identity and transport peer",
            node_id=policy.node_id,
            outcome="paired",
            details={"policy_sha256": _hash(raw)},
        )

    def attest(
        self,
        attestation: RemoteNodeAttestation,
        *,
        proof: bytes,
        authenticator: RemoteNodeAuthenticator,
        now_ns: int,
    ) -> None:
        if not isinstance(attestation, RemoteNodeAttestation):
            raise TypeError("attestation must be a RemoteNodeAttestation")
        normalized_proof = self._proof(proof)
        _positive(now_ns, "now_ns")
        if not callable(getattr(authenticator, "verify_attestation", None)):
            raise TypeError("authenticator cannot verify attestations")
        statement = attestation.to_json()
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT * FROM remote_nodes WHERE node_id=?", (attestation.node_id,)
            ).fetchone()
            if row is None:
                raise KeyError(attestation.node_id)
            policy = self._policy(row)
            prior = self._attestation(row)
            if row["status"] != "paired":
                raise RemoteNodeUnavailable("remote-node trust is revoked")
            if (
                attestation.identity_sha256 != policy.expected_identity_sha256
                or attestation.transport_peer_sha256
                != policy.expected_transport_peer_sha256
            ):
                raise PermissionError("remote-node identity or transport peer differs")
            if not set(attestation.capabilities) <= set(policy.allowed_capabilities):
                raise PermissionError("remote node asserted an unpaired capability")
            if not set(attestation.roles) <= set(policy.allowed_roles):
                raise PermissionError("remote node asserted an unpaired role")
            if not _resource_at_most(attestation.capacity, policy.capacity_ceiling):
                raise PermissionError("remote node asserted capacity above its policy ceiling")
            if attestation.expires_at_ns - attestation.observed_at_ns > policy.max_attestation_ttl_ns:
                raise ValueError("remote-node attestation TTL exceeds policy")
            if not attestation.observed_at_ns <= now_ns <= attestation.expires_at_ns:
                raise ValueError("remote-node attestation is not currently fresh")
            if prior is not None:
                if attestation.sequence < prior.sequence:
                    raise RemoteNodeConflict("remote-node attestation sequence regressed")
                if attestation.sequence == prior.sequence:
                    if statement != prior.to_json() or _hash(normalized_proof) != row["attestation_proof_sha256"]:
                        raise RemoteNodeConflict("remote-node attestation sequence conflicts")
                    connection.commit()
                    return
            verified = authenticator.verify_attestation(
                node_id=attestation.node_id,
                statement=statement,
                proof=normalized_proof,
                expected_identity_sha256=policy.expected_identity_sha256,
                expected_transport_peer_sha256=policy.expected_transport_peer_sha256,
            )
            if verified is not True:
                raise PermissionError("remote-node attestation proof was rejected")
            connection.execute(
                "UPDATE remote_nodes SET revision=revision+1,attestation_json=?,"
                "attestation_sha256=?,attestation_proof_sha256=? WHERE node_id=?",
                (statement, _hash(statement), _hash(normalized_proof), attestation.node_id),
            )
            connection.execute(
                "INSERT INTO remote_transitions "
                "(node_id,assignment_id,event_type,observed_at_ns,evidence_sha256) "
                "VALUES (?,NULL,'attested',?,?)",
                (attestation.node_id, now_ns, _hash(statement)),
            )
            connection.commit()
        except BaseException:
            if connection.in_transaction:
                connection.rollback()
            raise
        finally:
            connection.close()
        self._log(
            "remote_node.attested",
            "Remote-node capability and capacity attestation accepted",
            node_id=attestation.node_id,
            outcome="accepted",
            details={
                "attestation_sha256": _hash(statement),
                "sequence": attestation.sequence,
                "health": attestation.health,
            },
        )

    def status(self, node_id: str, *, now_ns: int) -> dict[str, Any]:
        normalized = _identifier(node_id, "node_id")
        _positive(now_ns, "now_ns")
        connection = self._connect()
        try:
            row = connection.execute(
                "SELECT * FROM remote_nodes WHERE node_id=?", (normalized,)
            ).fetchone()
            if row is None:
                raise KeyError(normalized)
            policy = self._policy(row)
            attestation = self._attestation(row)
            active = connection.execute(
                "SELECT COUNT(*) FROM remote_assignments "
                "WHERE json_extract(record_json,'$.request.node_id')=? "
                "AND json_extract(record_json,'$.status') IN ('active','cleanup_required')",
                (normalized,),
            ).fetchone()[0]
        finally:
            connection.close()
        fresh = attestation is not None and now_ns <= attestation.expires_at_ns
        eligible = (
            row["status"] == "paired"
            and fresh
            and attestation is not None
            and attestation.health == "ready"
        )
        ceiling = (
            min(
                policy.max_concurrent_assignments,
                attestation.capacity.process_slots,
            )
            if eligible and attestation is not None
            else 0
        )
        return {
            "node_id": normalized,
            "trust_status": row["status"],
            "revision": row["revision"],
            "policy_sha256": row["policy_sha256"],
            "attestation": None if attestation is None else attestation.as_dict(),
            "attestation_fresh": fresh,
            "active_or_cleanup_assignments": active,
            "admission_eligible": eligible,
            "available_assignment_slots": max(0, ceiling - active),
        }

    def _eligible_locked(
        self,
        connection: sqlite3.Connection,
        request: RemoteWorkRequest,
        *,
        now_ns: int,
    ) -> tuple[RemoteNodeTrustPolicy, RemoteNodeAttestation]:
        row = connection.execute(
            "SELECT * FROM remote_nodes WHERE node_id=?", (request.node_id,)
        ).fetchone()
        if row is None:
            raise RemoteNodeUnavailable("remote node is not paired")
        policy = self._policy(row)
        attestation = self._attestation(row)
        if row["status"] != "paired":
            raise RemoteNodeUnavailable("remote-node trust is revoked")
        if attestation is None or now_ns > attestation.expires_at_ns:
            raise RemoteNodeUnavailable("remote-node attestation is absent or stale")
        if attestation.health != "ready":
            raise RemoteNodeUnavailable("remote node is not ready")
        if request.deadline_at_ns < now_ns:
            raise RemoteNodeUnavailable("remote work deadline has passed")
        if request.capability not in policy.allowed_capabilities or request.capability not in attestation.capabilities:
            raise RemoteNodeUnavailable("remote capability is not eligible")
        if request.role not in policy.allowed_roles or request.role not in attestation.roles:
            raise RemoteNodeUnavailable("remote role is not eligible")
        if request.data_class not in policy.allowed_data_classes:
            raise RemoteNodeUnavailable("remote data class is not allowed")
        active = connection.execute(
            "SELECT COUNT(*) FROM remote_assignments "
            "WHERE json_extract(record_json,'$.request.node_id')=? "
            "AND json_extract(record_json,'$.status') IN ('active','cleanup_required')",
            (request.node_id,),
        ).fetchone()[0]
        ceiling = min(policy.max_concurrent_assignments, attestation.capacity.process_slots)
        if active >= ceiling:
            raise RemoteNodeUnavailable("remote node has no qualified assignment slot")
        return policy, attestation

    def reserve(
        self,
        request: RemoteWorkRequest,
        global_receipt: GlobalResourceLeaseReceipt,
        *,
        now_ns: int,
    ) -> tuple[RemoteAssignment, bool]:
        if not isinstance(request, RemoteWorkRequest):
            raise TypeError("request must be a RemoteWorkRequest")
        if not isinstance(global_receipt, GlobalResourceLeaseReceipt):
            raise TypeError("global_receipt must be a GlobalResourceLeaseReceipt")
        _positive(now_ns, "now_ns")
        global_request = global_receipt.request
        if (
            global_request.operation_id != request.operation_id
            or global_request.workload_id != request.workload_id
            or global_request.requested.provider_slots_by_provider.get(
                remote_provider_id(request.node_id), 0
            )
            != 1
        ):
            raise PermissionError("H2 receipt is not the exact remote-node slot request")
        request_raw = request.to_json()
        global_raw = global_receipt.to_json()
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            existing = connection.execute(
                "SELECT * FROM remote_assignments WHERE request_id=?", (request.request_id,)
            ).fetchone()
            if existing is not None:
                assignment, stored_global = self._assignment(existing)
                if request_raw != assignment.request.to_json() or global_raw != stored_global.to_json():
                    raise RemoteNodeConflict("remote request identity conflicts with durable input")
                if assignment.status in {"abandoned", "completed"}:
                    raise RemoteNodeUnavailable("remote request identity is terminal")
                connection.commit()
                return assignment, True
            _, attestation = self._eligible_locked(connection, request, now_ns=now_ns)
            fencing_token = connection.execute(
                "SELECT next_fencing_token FROM remote_meta WHERE singleton=1"
            ).fetchone()[0]
            assignment_id = "remote-assignment-" + _hash(
                request_raw + b"\0" + global_receipt.request_sha256.encode()
            )[:40]
            assignment = RemoteAssignment(
                REMOTE_NODE_SCHEMA_VERSION,
                assignment_id,
                request,
                "active",
                fencing_token,
                attestation.sequence,
                global_receipt.lease_id,
                global_receipt.fencing_token,
                now_ns,
                None,
                None,
            )
            record = _canonical_json(assignment.as_dict())
            connection.execute(
                "INSERT INTO remote_assignments "
                "(assignment_id,request_id,request_sha256,record_json,record_sha256,"
                "global_receipt_json,global_receipt_sha256) VALUES (?,?,?,?,?,?,?)",
                (
                    assignment.assignment_id,
                    request.request_id,
                    _hash(request_raw),
                    record,
                    _hash(record),
                    global_raw,
                    _hash(global_raw),
                ),
            )
            connection.execute(
                "UPDATE remote_meta SET next_fencing_token=? WHERE singleton=1",
                (fencing_token + 1,),
            )
            connection.execute(
                "INSERT INTO remote_transitions "
                "(node_id,assignment_id,event_type,observed_at_ns,evidence_sha256) "
                "VALUES (?,?,'reserved',?,?)",
                (request.node_id, assignment.assignment_id, now_ns, _hash(record)),
            )
            connection.commit()
        except BaseException:
            if connection.in_transaction:
                connection.rollback()
            raise
        finally:
            connection.close()
        self._log(
            "remote_node.assignment.reserved",
            "Remote-node assignment reserved under exact H2 lease and local fence",
            node_id=request.node_id,
            assignment_id=assignment.assignment_id,
            outcome="reserved",
            details={
                "fencing_token": assignment.fencing_token,
                "global_lease_id": assignment.global_lease_id,
                "input_sha256": request.input_sha256,
            },
        )
        return assignment, False

    def abandon(
        self,
        assignment_id: str,
        *,
        fencing_token: int,
        now_ns: int,
        reason: str,
    ) -> RemoteAssignment:
        return self._transition_assignment(
            assignment_id,
            fencing_token=fencing_token,
            now_ns=now_ns,
            status="abandoned",
            reason=reason,
        )

    def cleanup_required(
        self,
        assignment_id: str,
        *,
        fencing_token: int,
        now_ns: int,
        reason: str,
    ) -> RemoteAssignment:
        return self._transition_assignment(
            assignment_id,
            fencing_token=fencing_token,
            now_ns=now_ns,
            status="cleanup_required",
            reason=reason,
        )

    def _transition_assignment(
        self,
        assignment_id: str,
        *,
        fencing_token: int,
        now_ns: int,
        status: str,
        reason: str,
    ) -> RemoteAssignment:
        normalized = _identifier(assignment_id, "assignment_id")
        _positive(fencing_token, "fencing_token")
        _positive(now_ns, "now_ns")
        if status not in {"abandoned", "cleanup_required"}:
            raise ValueError("local remote-assignment transition is unsupported")
        if not isinstance(reason, str) or not reason or len(reason) > 512:
            raise ValueError("reason is outside its bound")
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT * FROM remote_assignments WHERE assignment_id=?", (normalized,)
            ).fetchone()
            if row is None:
                raise KeyError(normalized)
            current, _ = self._assignment(row)
            if current.fencing_token != fencing_token:
                raise PermissionError("remote assignment fencing token differs")
            if current.status == status:
                connection.commit()
                return current
            if current.status not in {"active", "cleanup_required"}:
                raise RemoteNodeUnavailable("remote assignment is terminal")
            if status == "abandoned" and current.status != "active":
                raise RemoteNodeUnavailable("cleanup-required work needs signed termination")
            updated = RemoteAssignment(
                current.schema_version,
                current.assignment_id,
                current.request,
                status,
                current.fencing_token,
                current.attestation_sequence,
                current.global_lease_id,
                current.global_fencing_token,
                current.created_at_ns,
                now_ns if status == "abandoned" else None,
                reason if status == "abandoned" else None,
            )
            raw = _canonical_json(updated.as_dict())
            connection.execute(
                "UPDATE remote_assignments SET record_json=?,record_sha256=? "
                "WHERE assignment_id=?",
                (raw, _hash(raw), normalized),
            )
            connection.execute(
                "INSERT INTO remote_transitions "
                "(node_id,assignment_id,event_type,observed_at_ns,evidence_sha256) "
                "VALUES (?,?,?,?,?)",
                (current.request.node_id, normalized, status, now_ns, _hash(reason.encode())),
            )
            connection.commit()
        except BaseException:
            if connection.in_transaction:
                connection.rollback()
            raise
        finally:
            connection.close()
        return updated

    def complete(
        self,
        receipt: RemoteCompletionReceipt,
        *,
        proof: bytes,
        authenticator: RemoteNodeAuthenticator,
        now_ns: int,
    ) -> tuple[RemoteAssignment, bool]:
        if not isinstance(receipt, RemoteCompletionReceipt):
            raise TypeError("receipt must be a RemoteCompletionReceipt")
        normalized_proof = self._proof(proof)
        _positive(now_ns, "now_ns")
        if now_ns < receipt.completed_at_ns:
            raise ValueError("completion observation precedes remote completion")
        if not callable(getattr(authenticator, "verify_completion", None)):
            raise TypeError("authenticator cannot verify completions")
        statement = receipt.to_json()
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT * FROM remote_assignments WHERE assignment_id=?",
                (receipt.assignment_id,),
            ).fetchone()
            if row is None:
                raise KeyError(receipt.assignment_id)
            assignment, _ = self._assignment(row)
            node_row = connection.execute(
                "SELECT * FROM remote_nodes WHERE node_id=?", (assignment.request.node_id,)
            ).fetchone()
            if node_row is None:
                raise RemoteNodeError("remote assignment lost its paired node")
            policy = self._policy(node_row)
            if (
                receipt.node_id != assignment.request.node_id
                or receipt.fencing_token != assignment.fencing_token
                or receipt.attestation_sequence != assignment.attestation_sequence
            ):
                raise PermissionError("remote completion identity or fence differs")
            if assignment.status == "completed":
                if (
                    row["completion_json"] is None
                    or bytes(row["completion_json"]) != statement
                    or row["completion_sha256"] != _hash(statement)
                    or row["completion_proof_sha256"] != _hash(normalized_proof)
                ):
                    raise RemoteNodeConflict("remote completion replay differs")
                connection.commit()
                return assignment, True
            if assignment.status not in {"active", "cleanup_required"}:
                raise RemoteNodeUnavailable("remote assignment is terminal")
            verified = authenticator.verify_completion(
                node_id=receipt.node_id,
                statement=statement,
                proof=normalized_proof,
                expected_identity_sha256=policy.expected_identity_sha256,
                expected_transport_peer_sha256=policy.expected_transport_peer_sha256,
            )
            if verified is not True:
                raise PermissionError("remote completion proof was rejected")
            updated = RemoteAssignment(
                assignment.schema_version,
                assignment.assignment_id,
                assignment.request,
                "completed",
                assignment.fencing_token,
                assignment.attestation_sequence,
                assignment.global_lease_id,
                assignment.global_fencing_token,
                assignment.created_at_ns,
                now_ns,
                receipt.status,
            )
            raw = _canonical_json(updated.as_dict())
            connection.execute(
                "UPDATE remote_assignments SET record_json=?,record_sha256=?,"
                "completion_json=?,completion_sha256=?,completion_proof_sha256=? "
                "WHERE assignment_id=?",
                (
                    raw,
                    _hash(raw),
                    statement,
                    _hash(statement),
                    _hash(normalized_proof),
                    assignment.assignment_id,
                ),
            )
            connection.execute(
                "INSERT INTO remote_transitions "
                "(node_id,assignment_id,event_type,observed_at_ns,evidence_sha256) "
                "VALUES (?,?,'completed',?,?)",
                (
                    assignment.request.node_id,
                    assignment.assignment_id,
                    now_ns,
                    receipt.evidence_sha256,
                ),
            )
            connection.commit()
        except BaseException:
            if connection.in_transaction:
                connection.rollback()
            raise
        finally:
            connection.close()
        self._log(
            "remote_node.assignment.completed",
            "Signed remote-node completion accepted",
            node_id=assignment.request.node_id,
            assignment_id=assignment.assignment_id,
            outcome=receipt.status,
            details={
                "output_sha256": receipt.output_sha256,
                "evidence_sha256": receipt.evidence_sha256,
            },
        )
        return updated, False

    def assignment(self, assignment_id: str) -> RemoteAssignment:
        normalized = _identifier(assignment_id, "assignment_id")
        connection = self._connect()
        try:
            row = connection.execute(
                "SELECT * FROM remote_assignments WHERE assignment_id=?", (normalized,)
            ).fetchone()
        finally:
            connection.close()
        if row is None:
            raise KeyError(normalized)
        return self._assignment(row)[0]

    def revoke(self, node_id: str, *, operator_id: str, now_ns: int, reason: str) -> None:
        normalized = _identifier(node_id, "node_id")
        _identifier(operator_id, "operator_id")
        _positive(now_ns, "now_ns")
        if not isinstance(reason, str) or not reason or len(reason) > 512:
            raise ValueError("reason is outside its bound")
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT * FROM remote_nodes WHERE node_id=?", (normalized,)
            ).fetchone()
            if row is None:
                raise KeyError(normalized)
            policy = self._policy(row)
            if policy.operator_id != operator_id:
                raise PermissionError("only the pairing operator may revoke this node")
            if row["status"] == "revoked":
                connection.commit()
                return
            connection.execute(
                "UPDATE remote_nodes SET status='revoked',revision=revision+1 WHERE node_id=?",
                (normalized,),
            )
            connection.execute(
                "INSERT INTO remote_transitions "
                "(node_id,assignment_id,event_type,observed_at_ns,evidence_sha256) "
                "VALUES (?,NULL,'revoked',?,?)",
                (normalized, now_ns, _hash(reason.encode())),
            )
            connection.commit()
        except BaseException:
            if connection.in_transaction:
                connection.rollback()
            raise
        finally:
            connection.close()


class RemoteNodeAdapter:
    """Cross-authority coordinator; it starts no network activity itself."""

    def __init__(
        self,
        authority: RemoteNodeAuthority,
        broker: GlobalResourceBroker,
    ) -> None:
        if not isinstance(authority, RemoteNodeAuthority):
            raise TypeError("authority must be a RemoteNodeAuthority")
        if not isinstance(broker, GlobalResourceBroker):
            raise TypeError("broker must be a GlobalResourceBroker")
        self.authority = authority
        self.broker = broker

    def admit(
        self,
        remote_request: RemoteWorkRequest,
        global_request: GlobalResourceRequest,
        *,
        now_ns: int,
    ) -> RemoteNodeLease:
        if not isinstance(remote_request, RemoteWorkRequest):
            raise TypeError("remote_request must be a RemoteWorkRequest")
        if not isinstance(global_request, GlobalResourceRequest):
            raise TypeError("global_request must be a GlobalResourceRequest")
        outcome = self.broker.admit(global_request, now_ns=now_ns)
        if not outcome.admitted or outcome.receipt is None:
            raise RemoteNodeUnavailable(
                f"H2 rejected remote-node work: {outcome.reason or 'not admitted'}"
            )
        receipt = outcome.receipt
        created = False
        try:
            assignment, replayed = self.authority.reserve(
                remote_request, receipt, now_ns=now_ns
            )
            created = not replayed
            self.broker.bind_activity(
                receipt,
                activity_kind="remote_job",
                activity_id=assignment.assignment_id,
                now_ns=now_ns,
            )
        except BaseException:
            if created:
                self.authority.abandon(
                    assignment.assignment_id,
                    fencing_token=assignment.fencing_token,
                    now_ns=now_ns,
                    reason="admission_compensation",
                )
            if not outcome.replayed:
                self.broker.release(
                    lease_id=receipt.lease_id,
                    fencing_token=receipt.fencing_token,
                    owner_instance_id=receipt.request.owner_instance_id,
                    operation_id=receipt.request.operation_id,
                    now_ns=now_ns,
                    reason="remote_admission_failed",
                )
            raise
        return RemoteNodeLease(assignment, receipt, outcome.replayed and replayed)

    def complete(
        self,
        lease: RemoteNodeLease,
        completion: RemoteCompletionReceipt,
        *,
        proof: bytes,
        authenticator: RemoteNodeAuthenticator,
        now_ns: int,
    ) -> RemoteAssignment:
        if not isinstance(lease, RemoteNodeLease):
            raise TypeError("lease must be a RemoteNodeLease")
        if completion.assignment_id != lease.assignment.assignment_id:
            raise ValueError("completion does not belong to the remote-node lease")
        assignment, _ = self.authority.complete(
            completion,
            proof=proof,
            authenticator=authenticator,
            now_ns=now_ns,
        )
        receipt = lease.global_receipt
        self.broker.confirm_activity_stopped(
            lease_id=receipt.lease_id,
            fencing_token=receipt.fencing_token,
            owner_instance_id=receipt.request.owner_instance_id,
            operation_id=receipt.request.operation_id,
            activity_kind="remote_job",
            activity_id=assignment.assignment_id,
            now_ns=now_ns,
            reason=f"remote_{completion.status}",
        )
        self.broker.release(
            lease_id=receipt.lease_id,
            fencing_token=receipt.fencing_token,
            owner_instance_id=receipt.request.owner_instance_id,
            operation_id=receipt.request.operation_id,
            now_ns=now_ns,
            reason=f"remote_{completion.status}",
        )
        return assignment


__all__ = [
    "MAX_REMOTE_ATTESTATION_TTL_NS",
    "MAX_REMOTE_NODE_JSON_BYTES",
    "MAX_REMOTE_PROOF_BYTES",
    "REMOTE_NODE_PROTOCOL_VERSION",
    "REMOTE_NODE_SCHEMA_VERSION",
    "RemoteAssignment",
    "RemoteCompletionReceipt",
    "RemoteNodeAdapter",
    "RemoteNodeAttestation",
    "RemoteNodeAuthenticator",
    "RemoteNodeAuthority",
    "RemoteNodeConflict",
    "RemoteNodeError",
    "RemoteNodeLease",
    "RemoteNodeTrustPolicy",
    "RemoteNodeUnavailable",
    "RemoteWorkRequest",
    "remote_provider_id",
]
