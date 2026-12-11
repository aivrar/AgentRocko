"""Durable private-worker and internal-listener lifecycle composition.

The existing listener state machine owns listener lease transitions and distro
containment owns exact process identity.  This module composes those authorities
into one worker registry; it does not replace either one.
"""

from __future__ import annotations

import hashlib
import json
import os
import socket
import sqlite3
import stat
import threading
import time
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, replace
from pathlib import Path
from types import MappingProxyType
from typing import Any

from .contract_spine import AGENT_ROCKO_SERVICE_ID, ListenerLease
from .distro_containment import ContainedProcessRecord, DistroProcessContainment
from .internal_listener_authority import (
    InternalListenerAuthorityState,
    ReadyEvidence,
    commit_listener,
    discover_listeners,
    release_listener,
    renew_listener,
    reserve_listener,
)
from .internal_listener_authority_checkpoint_store import (
    decode_checkpoint,
    encode_checkpoint,
    restore_authority_state,
)
from .operation_debug_log import OperationDebugLog
from .process_identity import observe_process_identity


PRIVATE_WORKER_SCHEMA_VERSION = 1
PRIVATE_WORKER_STORE_SCHEMA_VERSION = 3
MAX_PRIVATE_WORKERS = 4096
MAX_PRIVATE_WORKER_COMMANDS = 25_000
MAX_PRIVATE_WORKER_GENERATION_HOLDS = 4096
MAX_PRIVATE_WORKER_JSON_BYTES = 256 * 1024
MAX_PRIVATE_WORKER_INVENTORY_PAGE = 100
# A cycle can wait on several bounded SQLite writes plus a private HTTP probe.
# Retain a finite margin without admitting an expired or unconfirmed process.
DEFAULT_PRIVATE_WORKER_LEASE_NS = 120 * 1_000_000_000
DEFAULT_PRIVATE_WORKER_HEARTBEAT_SECONDS = 5.0

_MAX_SQLITE_INTEGER = 9_223_372_036_854_775_807

PRIVATE_WORKER_STATES = (
    "reserved",
    "process_live",
    "ready",
    "loading",
    "loaded",
    "busy",
    "draining",
    "unloading",
    "stopping",
    "stopped",
    "degraded",
    "quarantined",
    "failed",
)
PRIVATE_WORKER_WARM_POLICIES = ("on_demand", "warm", "idle_timeout")

_TERMINAL_WORKER_STATES = frozenset({"stopped", "failed", "quarantined"})
_TRANSITIONS = {
    "reserved": frozenset({"process_live", "stopping", "failed", "quarantined"}),
    "process_live": frozenset(
        {"ready", "stopping", "degraded", "failed", "quarantined"}
    ),
    "ready": frozenset(
        {"loading", "loaded", "busy", "draining", "stopping", "degraded"}
    ),
    "loading": frozenset(
        {"loaded", "ready", "draining", "stopping", "degraded", "failed"}
    ),
    "loaded": frozenset({"busy", "draining", "unloading", "stopping", "degraded"}),
    "busy": frozenset(
        {"loaded", "ready", "draining", "stopping", "degraded", "failed"}
    ),
    "draining": frozenset({"ready", "unloading", "stopping", "degraded"}),
    "unloading": frozenset({"ready", "stopping", "degraded", "failed"}),
    "stopping": frozenset({"stopped", "failed"}),
    "degraded": frozenset({"ready", "draining", "stopping", "failed", "quarantined"}),
    "quarantined": frozenset({"stopping", "stopped"}),
    "failed": frozenset(),
    "stopped": frozenset(),
}


class PrivateWorkerError(RuntimeError):
    """Base error for the private-worker composition."""


class PrivateWorkerConflict(PrivateWorkerError):
    """Raised for stale generations, illegal transitions, or command reuse."""


class PrivateWorkerListenerLeaseLost(PrivateWorkerConflict):
    """The exact listener reservation cannot be renewed; restart is required."""


class PrivateWorkerIntegrityError(PrivateWorkerError):
    """Raised when durable worker/listener state is inconsistent."""


def _id(value: Any, field: str) -> str:
    if (
        not isinstance(value, str)
        or not value
        or len(value.encode("utf-8")) > 256
        or any(
            character
            not in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789._:/-"
            for character in value
        )
    ):
        raise ValueError(f"{field} must be a bounded opaque identifier")
    return value


def _positive(value: Any, field: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValueError(f"{field} must be a positive integer")
    return value


def _canonical_json(value: Any, *, limit: int = MAX_PRIVATE_WORKER_JSON_BYTES) -> bytes:
    try:
        encoded = json.dumps(
            value,
            ensure_ascii=False,
            allow_nan=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
    except (RecursionError, TypeError, ValueError) as exc:
        raise ValueError("value must be finite JSON") from exc
    if len(encoded) > limit:
        raise ValueError("private-worker JSON exceeds its byte limit")
    return encoded


def _internal_command_id(action: str, *identity: Any) -> str:
    prefix = _id(action, "internal action")
    digest = hashlib.sha256(_canonical_json(list(identity))).hexdigest()
    return f"{prefix}-{digest}"


def _string_tuple(
    value: Sequence[str], field: str, *, maximum: int = 256
) -> tuple[str, ...]:
    if isinstance(value, (str, bytes, bytearray)) or not isinstance(value, Sequence):
        raise TypeError(f"{field} must be an array")
    normalized = tuple(value)
    if len(normalized) > maximum or len(normalized) != len(set(normalized)):
        raise ValueError(f"{field} is duplicate or exceeds its bound")
    for item in normalized:
        _id(item, field)
    return normalized


@dataclass(frozen=True)
class PrivateWorkerDefinition:
    """Static adapter behavior required before a worker can be advertised."""

    schema_version: int
    worker_id: str
    component_id: str
    capability_id: str
    host: str
    port: int
    readiness_kind: str
    readiness_target: str
    warm_policy: str
    idle_timeout_seconds: int | None
    supports_load: bool
    supports_unload: bool
    supports_cancel: bool
    supports_graceful_stop: bool
    supports_hard_release: bool
    supported_placement_families: tuple[str, ...]
    expected_output_kinds: tuple[str, ...]
    declared_blockers: tuple[str, ...]

    def __post_init__(self) -> None:
        if self.schema_version != PRIVATE_WORKER_SCHEMA_VERSION:
            raise ValueError("private-worker schema_version is unsupported")
        for field in ("worker_id", "component_id", "capability_id"):
            _id(getattr(self, field), field)
        if self.host not in {"127.0.0.1", "localhost", "::1"}:
            raise ValueError("private-worker host must be loopback")
        if (
            isinstance(self.port, bool)
            or not isinstance(self.port, int)
            or not 1 <= self.port <= 65535
        ):
            raise ValueError("private-worker port is invalid")
        if self.port == int(os.environ.get("AR_PORT", "10190")):
            raise ValueError("private worker cannot occupy the public ingress")
        if self.readiness_kind not in {"http", "socket", "callback"}:
            raise ValueError("readiness_kind is unsupported")
        if (
            not isinstance(self.readiness_target, str)
            or not self.readiness_target
            or len(self.readiness_target.encode("utf-8")) > 512
        ):
            raise ValueError("readiness_target is invalid")
        if self.warm_policy not in PRIVATE_WORKER_WARM_POLICIES:
            raise ValueError("warm_policy is unsupported")
        if self.idle_timeout_seconds is not None:
            _positive(self.idle_timeout_seconds, "idle_timeout_seconds")
        if self.warm_policy == "idle_timeout" and self.idle_timeout_seconds is None:
            raise ValueError("idle_timeout policy requires idle_timeout_seconds")
        if self.warm_policy != "idle_timeout" and self.idle_timeout_seconds is not None:
            raise ValueError("idle_timeout_seconds requires idle_timeout policy")
        for field in (
            "supports_load",
            "supports_unload",
            "supports_cancel",
            "supports_graceful_stop",
            "supports_hard_release",
        ):
            if not isinstance(getattr(self, field), bool):
                raise TypeError(f"{field} must be boolean")
        if not self.supports_hard_release:
            raise ValueError("every private worker must declare hard release")
        for field in (
            "supported_placement_families",
            "expected_output_kinds",
            "declared_blockers",
        ):
            object.__setattr__(self, field, _string_tuple(getattr(self, field), field))

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "worker_id": self.worker_id,
            "component_id": self.component_id,
            "capability_id": self.capability_id,
            "host": self.host,
            "port": self.port,
            "readiness_kind": self.readiness_kind,
            "readiness_target": self.readiness_target,
            "warm_policy": self.warm_policy,
            "idle_timeout_seconds": self.idle_timeout_seconds,
            "supports_load": self.supports_load,
            "supports_unload": self.supports_unload,
            "supports_cancel": self.supports_cancel,
            "supports_graceful_stop": self.supports_graceful_stop,
            "supports_hard_release": self.supports_hard_release,
            "supported_placement_families": list(self.supported_placement_families),
            "expected_output_kinds": list(self.expected_output_kinds),
            "declared_blockers": list(self.declared_blockers),
        }

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> "PrivateWorkerDefinition":
        if not isinstance(value, Mapping) or set(value) != set(
            cls.__dataclass_fields__
        ):
            raise ValueError("private-worker definition fields differ")
        fields = dict(value)
        for name in (
            "supported_placement_families",
            "expected_output_kinds",
            "declared_blockers",
        ):
            fields[name] = tuple(fields[name])
        return cls(**fields)


def tts_gateway_worker_definition(port: int) -> PrivateWorkerDefinition:
    """Declare the existing private TTS gateway without overstating its behavior."""

    return PrivateWorkerDefinition(
        schema_version=PRIVATE_WORKER_SCHEMA_VERSION,
        worker_id="tts-gateway",
        component_id="tts-engine",
        capability_id="tts.gateway",
        host="127.0.0.1",
        port=port,
        readiness_kind="http",
        readiness_target="/health",
        warm_policy="warm",
        idle_timeout_seconds=None,
        supports_load=False,
        supports_unload=False,
        supports_cancel=True,
        supports_graceful_stop=True,
        supports_hard_release=True,
        supported_placement_families=("cpu",),
        expected_output_kinds=("audio", "timing", "caption"),
        declared_blockers=(),
    )


def minimax_music3_worker_definition(
    port: int, *, resource_governed: bool = False
) -> PrivateWorkerDefinition:
    """Declare the transferred MiniMax worker's actual private lifecycle."""

    return PrivateWorkerDefinition(
        schema_version=PRIVATE_WORKER_SCHEMA_VERSION,
        worker_id="omni-minimax-music3",
        component_id="omni-minimax-music3",
        capability_id="omni.minimax_music3",
        host="127.0.0.1",
        port=port,
        readiness_kind="http",
        readiness_target="/health",
        warm_policy="on_demand",
        idle_timeout_seconds=None,
        supports_load=True,
        supports_unload=True,
        supports_cancel=False,
        supports_graceful_stop=True,
        supports_hard_release=True,
        supported_placement_families=("dedicated_single_device",),
        expected_output_kinds=("audio",),
        declared_blockers=(
            () if resource_governed else ("resource-admission-before-model-load",)
        ),
    )


def comfyui_worker_definition(
    instance_id: str,
    port: int,
    *,
    resource_governed: bool = False,
) -> PrivateWorkerDefinition:
    """Declare one independently contained, loopback-only ComfyUI process."""

    normalized = _id(instance_id, "instance_id")
    worker_id = _id(f"comfyui.{normalized}", "worker_id")
    return PrivateWorkerDefinition(
        schema_version=PRIVATE_WORKER_SCHEMA_VERSION,
        worker_id=worker_id,
        component_id=worker_id,
        capability_id="comfy.workflows",
        host="127.0.0.1",
        port=port,
        readiness_kind="http",
        readiness_target="/system_stats",
        warm_policy="on_demand",
        idle_timeout_seconds=None,
        supports_load=True,
        supports_unload=True,
        supports_cancel=True,
        supports_graceful_stop=False,
        supports_hard_release=True,
        supported_placement_families=(
            "dedicated_single_device",
            "component_placement",
            "staged_execution",
        ),
        expected_output_kinds=("image", "audio", "video"),
        declared_blockers=(
            () if resource_governed else ("resource-admission-before-process-start",)
        ),
    )


@dataclass(frozen=True)
class PrivateWorkerSnapshot:
    schema_version: int
    definition: PrivateWorkerDefinition
    generation: int
    lease_id: str
    holder_id: str
    operation_id: str
    state: str
    process: ContainedProcessRecord | None
    ready_observed_at_ns: int | None
    heartbeat_at_ns: int | None
    updated_at_ns: int
    cleanup_verified: bool
    failure_code: str | None

    def __post_init__(self) -> None:
        if self.schema_version != PRIVATE_WORKER_SCHEMA_VERSION:
            raise ValueError("worker snapshot schema_version is unsupported")
        if not isinstance(self.definition, PrivateWorkerDefinition):
            raise TypeError("definition must be a PrivateWorkerDefinition")
        _positive(self.generation, "generation")
        for field in ("lease_id", "holder_id", "operation_id"):
            _id(getattr(self, field), field)
        if self.state not in PRIVATE_WORKER_STATES:
            raise ValueError("private-worker state is unsupported")
        if self.process is not None:
            if not isinstance(self.process, ContainedProcessRecord):
                raise TypeError("process must be a ContainedProcessRecord or null")
            if self.process.component_id != self.definition.component_id:
                raise ValueError("process component does not match worker definition")
        if (
            self.state not in {"reserved", "failed", "quarantined", "stopped"}
            and self.process is None
        ):
            raise ValueError("live worker state requires an exact process")
        for field in ("ready_observed_at_ns", "heartbeat_at_ns"):
            if getattr(self, field) is not None:
                _positive(getattr(self, field), field)
        _positive(self.updated_at_ns, "updated_at_ns")
        if not isinstance(self.cleanup_verified, bool):
            raise TypeError("cleanup_verified must be boolean")
        if self.state == "stopped" and not self.cleanup_verified:
            raise ValueError("stopped worker requires verified cleanup")
        if self.failure_code is not None:
            _id(self.failure_code, "failure_code")

    @property
    def worker_id(self) -> str:
        return self.definition.worker_id

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "definition": self.definition.as_dict(),
            "generation": self.generation,
            "lease_id": self.lease_id,
            "holder_id": self.holder_id,
            "operation_id": self.operation_id,
            "state": self.state,
            "process": None if self.process is None else self.process.as_dict(),
            "ready_observed_at_ns": self.ready_observed_at_ns,
            "heartbeat_at_ns": self.heartbeat_at_ns,
            "updated_at_ns": self.updated_at_ns,
            "cleanup_verified": self.cleanup_verified,
            "failure_code": self.failure_code,
        }

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> "PrivateWorkerSnapshot":
        if not isinstance(value, Mapping) or set(value) != set(
            cls.__dataclass_fields__
        ):
            raise ValueError("private-worker snapshot fields differ")
        fields = dict(value)
        fields["definition"] = PrivateWorkerDefinition.from_dict(fields["definition"])
        if fields["process"] is not None:
            fields["process"] = ContainedProcessRecord(**fields["process"])
        return cls(**fields)


@dataclass(frozen=True)
class PrivateWorkerInventoryPage:
    """One bounded worker keyset page and its durable collection revision."""

    revision: int
    after_worker_id: str | None
    next_worker_id: str | None
    requested_limit: int
    workers: tuple[PrivateWorkerSnapshot, ...]
    has_more: bool

    def __post_init__(self) -> None:
        if (
            isinstance(self.revision, bool)
            or not isinstance(self.revision, int)
            or not 1 <= self.revision <= _MAX_SQLITE_INTEGER
        ):
            raise ValueError("private-worker inventory revision is invalid")
        for field in ("after_worker_id", "next_worker_id"):
            value = getattr(self, field)
            if value is not None:
                _id(value, field)
        if (
            isinstance(self.requested_limit, bool)
            or not isinstance(self.requested_limit, int)
            or not 1 <= self.requested_limit <= MAX_PRIVATE_WORKER_INVENTORY_PAGE
        ):
            raise ValueError("private-worker inventory limit is invalid")
        workers = tuple(self.workers)
        if any(not isinstance(worker, PrivateWorkerSnapshot) for worker in workers):
            raise TypeError("workers must contain PrivateWorkerSnapshot values")
        if len(workers) > self.requested_limit:
            raise ValueError("private-worker inventory page exceeds its limit")
        worker_ids = tuple(worker.worker_id for worker in workers)
        if worker_ids != tuple(sorted(set(worker_ids))):
            raise ValueError("private-worker inventory page must be unique and sorted")
        if self.after_worker_id is not None and any(
            worker_id <= self.after_worker_id for worker_id in worker_ids
        ):
            raise ValueError("private-worker inventory page precedes its cursor")
        object.__setattr__(self, "workers", workers)
        expected_next = workers[-1].worker_id if workers else self.after_worker_id
        if self.next_worker_id != expected_next:
            raise ValueError("private-worker inventory cursor is not its page tail")
        if not isinstance(self.has_more, bool):
            raise TypeError("private-worker inventory has_more must be boolean")
        if self.has_more and len(workers) != self.requested_limit:
            raise ValueError("private-worker inventory has_more requires a full page")


@dataclass(frozen=True)
class PrivateWorkerStopReceipt:
    worker_id: str
    generation: int
    prior_state: str
    final_state: str
    graceful_result: Mapping[str, Any] | None
    process_survivor_pid: int | None
    listener_released: bool
    cleanup_verified: bool
    completed_at_ns: int

    def __post_init__(self) -> None:
        _id(self.worker_id, "worker_id")
        _positive(self.generation, "generation")
        if (
            self.prior_state not in PRIVATE_WORKER_STATES
            or self.final_state not in PRIVATE_WORKER_STATES
        ):
            raise ValueError("stop receipt state is unsupported")
        if self.graceful_result is not None:
            if not isinstance(self.graceful_result, Mapping):
                raise TypeError("graceful_result must be an object or null")
            object.__setattr__(
                self,
                "graceful_result",
                MappingProxyType(
                    json.loads(_canonical_json(dict(self.graceful_result)))
                ),
            )
        if self.process_survivor_pid is not None:
            _positive(self.process_survivor_pid, "process_survivor_pid")
        if not isinstance(self.listener_released, bool) or not isinstance(
            self.cleanup_verified, bool
        ):
            raise TypeError("listener_released and cleanup_verified must be boolean")
        _positive(self.completed_at_ns, "completed_at_ns")

    def as_dict(self) -> dict[str, Any]:
        return {
            "worker_id": self.worker_id,
            "generation": self.generation,
            "prior_state": self.prior_state,
            "final_state": self.final_state,
            "graceful_result": None
            if self.graceful_result is None
            else json.loads(_canonical_json(dict(self.graceful_result))),
            "process_survivor_pid": self.process_survivor_pid,
            "listener_released": self.listener_released,
            "cleanup_verified": self.cleanup_verified,
            "completed_at_ns": self.completed_at_ns,
        }


class PrivateWorkerLifecycleAuthority:
    """Durable worker registry composed with listener leases and containment."""

    def __init__(
        self,
        database_path: str | Path,
        *,
        containment: DistroProcessContainment,
        build_id: str,
        instance_id: str,
        operation_log: OperationDebugLog | None = None,
        busy_timeout_ms: int = 5_000,
    ) -> None:
        if not isinstance(containment, DistroProcessContainment):
            raise TypeError("containment must be a DistroProcessContainment")
        self.database_path = Path(os.path.abspath(os.fspath(database_path)))
        self.containment = containment
        self.build_id = _id(build_id, "build_id")
        self.instance_id = _id(instance_id, "instance_id")
        if self.instance_id != containment.distro_instance_id:
            raise ValueError(
                "private-worker and containment distro instance IDs must agree"
            )
        if operation_log is not None and not isinstance(
            operation_log, OperationDebugLog
        ):
            raise TypeError("operation_log must be an OperationDebugLog or null")
        self.operation_log = operation_log
        if (
            isinstance(busy_timeout_ms, bool)
            or not isinstance(busy_timeout_ms, int)
            or not 1 <= busy_timeout_ms <= 60_000
        ):
            raise ValueError("busy_timeout_ms must be between 1 and 60000")
        self.busy_timeout_ms = busy_timeout_ms
        self.recovery_epoch = max(time.time_ns(), 1)
        self._prepare_path()
        self._initialize()
        self._demote_persisted_readiness()

    def _prepare_path(self) -> None:
        self.database_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        mode = self.database_path.parent.lstat().st_mode
        if stat.S_ISLNK(mode) or not stat.S_ISDIR(mode):
            raise PrivateWorkerError("private-worker parent must be a real directory")
        if self.database_path.exists() or self.database_path.is_symlink():
            mode = self.database_path.lstat().st_mode
            if stat.S_ISLNK(mode) or not stat.S_ISREG(mode):
                raise PrivateWorkerError(
                    "private-worker database must be a regular file"
                )

    @contextmanager
    def _connection(self) -> Iterator[sqlite3.Connection]:
        connection = sqlite3.connect(
            self.database_path,
            timeout=self.busy_timeout_ms / 1000,
            isolation_level=None,
        )
        try:
            connection.row_factory = sqlite3.Row
            connection.execute(f"PRAGMA busy_timeout={self.busy_timeout_ms}")
            connection.execute("PRAGMA trusted_schema=OFF")
            connection.execute("PRAGMA synchronous=FULL")
            yield connection
        finally:
            connection.close()

    def _initialize(self) -> None:
        empty_listener = _canonical_json(
            encode_checkpoint(InternalListenerAuthorityState())
        )
        previous_instance_id: str | None = None
        with self._connection() as connection:
            if (
                str(
                    connection.execute("PRAGMA journal_mode=DELETE").fetchone()[0]
                ).lower()
                != "delete"
            ):
                raise PrivateWorkerError(
                    "private-worker database must use DELETE journal mode"
                )
            user_version = int(connection.execute("PRAGMA user_version").fetchone()[0])
            if user_version not in (0, 1, 2, PRIVATE_WORKER_STORE_SCHEMA_VERSION):
                raise PrivateWorkerError(
                    "private-worker database schema is unsupported"
                )
            connection.execute("BEGIN IMMEDIATE")
            try:
                connection.execute(
                    """
                    CREATE TABLE IF NOT EXISTS private_worker_metadata (
                        singleton INTEGER PRIMARY KEY CHECK (singleton=1),
                        schema_version INTEGER NOT NULL,
                        build_id TEXT NOT NULL,
                        instance_id TEXT NOT NULL,
                        listener_state_json BLOB NOT NULL,
                        worker_collection_revision INTEGER NOT NULL DEFAULT 1
                            CHECK (
                                worker_collection_revision >= 1
                                AND worker_collection_revision <= 9223372036854775807
                            )
                    )
                    """
                )
                connection.execute(
                    """
                    CREATE TABLE IF NOT EXISTS private_workers (
                        worker_id TEXT PRIMARY KEY,
                        generation INTEGER NOT NULL CHECK (generation > 0),
                        snapshot_json BLOB NOT NULL,
                        updated_at_ns INTEGER NOT NULL CHECK (updated_at_ns > 0)
                    )
                    """
                )
                connection.execute(
                    """
                    CREATE TABLE IF NOT EXISTS private_worker_commands (
                        command_id TEXT PRIMARY KEY,
                        command_sha256 TEXT NOT NULL,
                        response_json BLOB NOT NULL,
                        completed_at_ns INTEGER NOT NULL CHECK (completed_at_ns > 0)
                    )
                    """
                )
                connection.execute(
                    "CREATE INDEX IF NOT EXISTS private_worker_commands_completed "
                    "ON private_worker_commands(completed_at_ns,command_id)"
                )
                if user_version == PRIVATE_WORKER_STORE_SCHEMA_VERSION and not connection.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name='private_worker_generation_holds'"
                ).fetchone():
                    raise PrivateWorkerIntegrityError("private-worker generation holds are missing")
                connection.execute("""
                    CREATE TABLE IF NOT EXISTS private_worker_generation_holds (
                        reference_id TEXT PRIMARY KEY,
                        worker_id TEXT NOT NULL,
                        generation INTEGER NOT NULL CHECK (generation > 0),
                        stopped_snapshot_json BLOB CHECK (length(stopped_snapshot_json) <= 262144)
                    )
                """)
                connection.execute(
                    "CREATE INDEX IF NOT EXISTS private_worker_generation_holds_identity "
                    "ON private_worker_generation_holds(worker_id,generation)"
                )
                metadata_columns = {
                    str(row["name"])
                    for row in connection.execute(
                        "PRAGMA table_info(private_worker_metadata)"
                    ).fetchall()
                }
                if "worker_collection_revision" not in metadata_columns:
                    if user_version == PRIVATE_WORKER_STORE_SCHEMA_VERSION:
                        raise PrivateWorkerIntegrityError(
                            "private-worker inventory metadata is missing"
                        )
                    connection.execute(
                        "ALTER TABLE private_worker_metadata ADD COLUMN "
                        "worker_collection_revision INTEGER NOT NULL DEFAULT 1 "
                        "CHECK (worker_collection_revision >= 1 AND "
                        "worker_collection_revision <= 9223372036854775807)"
                    )
                metadata_rows = connection.execute(
                    "SELECT *,typeof(schema_version) AS schema_version_type,"
                    "typeof(worker_collection_revision) AS revision_type "
                    "FROM private_worker_metadata ORDER BY singleton LIMIT 2"
                ).fetchall()
                if not metadata_rows:
                    connection.execute(
                        "INSERT INTO private_worker_metadata "
                        "(singleton,schema_version,build_id,instance_id,"
                        "listener_state_json,worker_collection_revision) "
                        "VALUES (1,?,?,?,?,1)",
                        (
                            PRIVATE_WORKER_STORE_SCHEMA_VERSION,
                            self.build_id,
                            self.instance_id,
                            empty_listener,
                        ),
                    )
                elif len(metadata_rows) != 1:
                    raise PrivateWorkerIntegrityError(
                        "private-worker metadata cardinality is invalid"
                    )
                else:
                    metadata = metadata_rows[0]
                    stored_schema = metadata["schema_version"]
                    revision = metadata["worker_collection_revision"]
                    if (
                        metadata["singleton"] != 1
                        or metadata["schema_version_type"] != "integer"
                        or not isinstance(stored_schema, int)
                        or stored_schema not in (1, 2, PRIVATE_WORKER_STORE_SCHEMA_VERSION)
                        or metadata["revision_type"] != "integer"
                        or not isinstance(revision, int)
                        or not 1 <= revision <= _MAX_SQLITE_INTEGER
                    ):
                        raise PrivateWorkerIntegrityError(
                            "private-worker database schema is unsupported"
                        )
                    if (
                        user_version == PRIVATE_WORKER_STORE_SCHEMA_VERSION
                        and stored_schema != PRIVATE_WORKER_STORE_SCHEMA_VERSION
                    ):
                        raise PrivateWorkerIntegrityError(
                            "private-worker database schema is unsupported"
                        )
                    if metadata["instance_id"] != self.instance_id:
                        previous_instance_id = str(metadata["instance_id"])
                    elif metadata["build_id"] != self.build_id:
                        connection.execute(
                            "UPDATE private_worker_metadata SET build_id=? "
                            "WHERE singleton=1",
                            (self.build_id,),
                        )
                    if stored_schema < PRIVATE_WORKER_STORE_SCHEMA_VERSION:
                        connection.execute(
                            "UPDATE private_worker_metadata SET schema_version=? "
                            "WHERE singleton=1",
                            (PRIVATE_WORKER_STORE_SCHEMA_VERSION,),
                        )
                connection.execute(
                    f"PRAGMA user_version={PRIVATE_WORKER_STORE_SCHEMA_VERSION}"
                )
                connection.execute("COMMIT")
            except BaseException:
                if connection.in_transaction:
                    connection.execute("ROLLBACK")
                raise
            if (
                connection.execute("PRAGMA user_version").fetchone()[0]
                != PRIVATE_WORKER_STORE_SCHEMA_VERSION
            ):
                raise PrivateWorkerError(
                    "private-worker database schema is unsupported"
                )
        if previous_instance_id is not None:
            self._rebind_previous_instance(previous_instance_id)
        if os.name != "nt":
            os.chmod(self.database_path, 0o600)

    def _rebind_previous_instance(self, previous_instance_id: str) -> None:
        """Reap exact prior-instance workers before accepting a new distro owner."""

        previous = DistroProcessContainment(
            self.containment.database_path,
            distro_instance_id=previous_instance_id,
            operation_log=self.operation_log,
        )
        now = max(time.time_ns(), 1)
        terminal, survivors, cgroup_survivors = previous.stop_all(observed_at_ns=now)
        if survivors or cgroup_survivors:
            raise PrivateWorkerIntegrityError(
                "prior distro instance retains private-worker processes"
            )
        terminal_by_identity = {
            (record.pid, record.process_start_token): record for record in terminal
        }
        empty_listener = _canonical_json(
            encode_checkpoint(InternalListenerAuthorityState())
        )
        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                metadata = connection.execute(
                    "SELECT * FROM private_worker_metadata WHERE singleton=1"
                ).fetchone()
                if metadata is None or metadata["instance_id"] != previous_instance_id:
                    raise PrivateWorkerConflict(
                        "private-worker instance changed during recovery"
                    )
                for row in connection.execute(
                    "SELECT * FROM private_workers ORDER BY worker_id"
                ).fetchall():
                    worker = self._snapshot_row(row)
                    process = worker.process
                    if process is not None:
                        process = terminal_by_identity.get(
                            (process.pid, process.process_start_token),
                            process,
                        )
                    self._save_worker(
                        connection,
                        replace(
                            worker,
                            state="stopped",
                            process=process,
                            ready_observed_at_ns=None,
                            heartbeat_at_ns=None,
                            updated_at_ns=now,
                            cleanup_verified=True,
                            failure_code="worker.previous_instance_reaped",
                        ),
                    )
                connection.execute(
                    "UPDATE private_worker_metadata SET build_id=?,instance_id=?,"
                    "listener_state_json=? WHERE singleton=1",
                    (self.build_id, self.instance_id, empty_listener),
                )
                connection.execute("COMMIT")
            except BaseException:
                if connection.in_transaction:
                    connection.execute("ROLLBACK")
                raise
        if self.operation_log is not None:
            self.operation_log.emit(
                level="INFO",
                event_type="private_worker.instance.rebound",
                component="private-worker.lifecycle",
                message="Reaped the prior distro instance before rebinding workers.",
                correlation={
                    "previous_instance_id": previous_instance_id,
                    "instance_id": self.instance_id,
                },
                details={"terminal_process_count": len(terminal)},
                outcome="clean",
                durable=True,
            )

    def _demote_persisted_readiness(self) -> None:
        """Never trust readiness merely because a prior process persisted it."""

        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                state = self._listener_state(connection)
                recovery_now = max(time.time_ns(), state.last_now)
                restored = restore_authority_state(state, recovery_now)
                self._store_listener_state(connection, restored)
                rows = connection.execute(
                    "SELECT * FROM private_workers ORDER BY worker_id"
                ).fetchall()
                for row in rows:
                    worker = self._snapshot_row(row)
                    if worker.state == "stopped" and worker.cleanup_verified:
                        continue
                    lease_restored = worker.lease_id in restored.reservations
                    demoted = replace(
                        worker,
                        state="reserved" if lease_restored else "quarantined",
                        ready_observed_at_ns=None,
                        updated_at_ns=recovery_now,
                        cleanup_verified=False,
                        failure_code=(
                            worker.failure_code
                            if lease_restored
                            else "worker.listener_lease_expired"
                        ),
                    )
                    self._save_worker(connection, demoted)
                connection.execute("COMMIT")
            except BaseException:
                if connection.in_transaction:
                    connection.execute("ROLLBACK")
                raise

    def _emit(
        self,
        event_type: str,
        snapshot: PrivateWorkerSnapshot,
        *,
        outcome: str,
    ) -> None:
        if self.operation_log is None:
            return
        self.operation_log.emit(
            level="INFO" if outcome not in {"failed", "quarantined"} else "ERROR",
            event_type=event_type,
            component="private-worker.lifecycle",
            message="Changed an exact private-worker lifecycle record.",
            correlation={
                "worker_id": snapshot.worker_id,
                "operation_id": snapshot.operation_id,
            },
            details={
                "generation": snapshot.generation,
                "state": snapshot.state,
                "component_id": snapshot.definition.component_id,
                "capability_id": snapshot.definition.capability_id,
                "process_pid": None
                if snapshot.process is None
                else snapshot.process.pid,
                "cleanup_verified": snapshot.cleanup_verified,
            },
            outcome=outcome,
            durable=True,
        )

    @staticmethod
    def _logical_now(state: InternalListenerAuthorityState, observed_at_ns: int) -> int:
        _positive(observed_at_ns, "observed_at_ns")
        return max(observed_at_ns, state.last_now)

    @staticmethod
    def _listener_state(
        connection: sqlite3.Connection,
    ) -> InternalListenerAuthorityState:
        row = connection.execute(
            "SELECT listener_state_json FROM private_worker_metadata WHERE singleton=1"
        ).fetchone()
        if row is None:
            raise PrivateWorkerIntegrityError("private-worker metadata is missing")
        try:
            payload = json.loads(bytes(row["listener_state_json"]).decode("utf-8"))
            return decode_checkpoint(payload)
        except Exception as exc:
            raise PrivateWorkerIntegrityError("listener checkpoint is invalid") from exc

    @staticmethod
    def _store_listener_state(
        connection: sqlite3.Connection, state: InternalListenerAuthorityState
    ) -> None:
        connection.execute(
            "UPDATE private_worker_metadata SET listener_state_json=? WHERE singleton=1",
            (_canonical_json(encode_checkpoint(state)),),
        )

    @staticmethod
    def _snapshot_row(row: sqlite3.Row) -> PrivateWorkerSnapshot:
        try:
            value = json.loads(bytes(row["snapshot_json"]).decode("utf-8"))
            snapshot = PrivateWorkerSnapshot.from_dict(value)
        except Exception as exc:
            raise PrivateWorkerIntegrityError(
                "stored worker snapshot is invalid"
            ) from exc
        if (
            snapshot.worker_id != row["worker_id"]
            or snapshot.generation != row["generation"]
        ):
            raise PrivateWorkerIntegrityError("worker row and snapshot disagree")
        return snapshot

    def _worker(
        self, connection: sqlite3.Connection, worker_id: str
    ) -> PrivateWorkerSnapshot | None:
        row = connection.execute(
            "SELECT * FROM private_workers WHERE worker_id=?", (worker_id,)
        ).fetchone()
        return None if row is None else self._snapshot_row(row)

    @staticmethod
    def _advance_worker_collection_revision(
        connection: sqlite3.Connection,
    ) -> None:
        rows = connection.execute(
            "SELECT singleton,worker_collection_revision AS revision,"
            "typeof(worker_collection_revision) AS revision_type "
            "FROM private_worker_metadata ORDER BY singleton LIMIT 2"
        ).fetchall()
        if (
            len(rows) != 1
            or rows[0]["singleton"] != 1
            or rows[0]["revision_type"] != "integer"
            or not isinstance(rows[0]["revision"], int)
            or not 1 <= rows[0]["revision"] <= _MAX_SQLITE_INTEGER
        ):
            raise PrivateWorkerIntegrityError(
                "private-worker inventory revision is invalid"
            )
        revision = rows[0]["revision"]
        if revision == _MAX_SQLITE_INTEGER:
            raise PrivateWorkerIntegrityError(
                "private-worker inventory revision is exhausted"
            )
        changed = connection.execute(
            "UPDATE private_worker_metadata SET worker_collection_revision=? "
            "WHERE singleton=1 AND worker_collection_revision=?",
            (revision + 1, revision),
        )
        if changed.rowcount != 1:
            raise PrivateWorkerIntegrityError(
                "private-worker inventory revision changed concurrently"
            )

    @classmethod
    def _save_worker(
        cls, connection: sqlite3.Connection, snapshot: PrivateWorkerSnapshot
    ) -> None:
        encoded_snapshot = _canonical_json(snapshot.as_dict())
        existing = connection.execute(
            "SELECT generation,snapshot_json,updated_at_ns FROM private_workers "
            "WHERE worker_id=?",
            (snapshot.worker_id,),
        ).fetchone()
        if existing is not None:
            try:
                existing_snapshot = bytes(existing["snapshot_json"])
            except (TypeError, ValueError) as exc:
                raise PrivateWorkerIntegrityError(
                    "stored worker snapshot is invalid"
                ) from exc
            if (
                existing["generation"] == snapshot.generation
                and existing["updated_at_ns"] == snapshot.updated_at_ns
                and existing_snapshot == encoded_snapshot
            ):
                return
        connection.execute(
            "INSERT INTO private_workers (worker_id,generation,snapshot_json,updated_at_ns) "
            "VALUES (?,?,?,?) ON CONFLICT(worker_id) DO UPDATE SET "
            "generation=excluded.generation,snapshot_json=excluded.snapshot_json,"
            "updated_at_ns=excluded.updated_at_ns",
            (
                snapshot.worker_id,
                snapshot.generation,
                encoded_snapshot,
                snapshot.updated_at_ns,
            ),
        )
        if snapshot.state == "stopped" and snapshot.cleanup_verified:
            # Capture the exact stop in the same transaction as H1 truth. Ordinary
            # command/heartbeat pruning cannot remove an unresolved job's proof.
            connection.execute(
                "UPDATE private_worker_generation_holds SET stopped_snapshot_json=? "
                "WHERE worker_id=? AND generation=? AND stopped_snapshot_json IS NULL",
                (encoded_snapshot, snapshot.worker_id, snapshot.generation),
            )
        cls._advance_worker_collection_revision(connection)

    @staticmethod
    def _command_hash(command: Mapping[str, Any]) -> str:
        return hashlib.sha256(_canonical_json(dict(command))).hexdigest()

    def _replay(
        self,
        connection: sqlite3.Connection,
        command_id: str,
        command_hash: str,
    ) -> Mapping[str, Any] | None:
        row = connection.execute(
            "SELECT * FROM private_worker_commands WHERE command_id=?", (command_id,)
        ).fetchone()
        if row is None:
            return None
        if row["command_sha256"] != command_hash:
            raise PrivateWorkerConflict("command_id was reused with different input")
        return json.loads(bytes(row["response_json"]).decode("utf-8"))

    @staticmethod
    def _record_command(
        connection: sqlite3.Connection,
        command_id: str,
        command_hash: str,
        response: Mapping[str, Any],
        completed_at_ns: int,
    ) -> None:
        connection.execute(
            "INSERT INTO private_worker_commands VALUES (?,?,?,?)",
            (
                command_id,
                command_hash,
                _canonical_json(dict(response)),
                completed_at_ns,
            ),
        )
        connection.execute(
            "DELETE FROM private_worker_commands WHERE command_id IN ("
            "SELECT command_id FROM private_worker_commands "
            "ORDER BY completed_at_ns DESC,command_id DESC LIMIT -1 OFFSET ?)",
            (MAX_PRIVATE_WORKER_COMMANDS,),
        )

    @staticmethod
    def _port_available(host: str, port: int) -> bool:
        family = socket.AF_INET6 if host == "::1" else socket.AF_INET
        with socket.socket(family, socket.SOCK_STREAM) as probe:
            probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                probe.bind((host, port))
            except OSError:
                return False
        return True

    def reserve(
        self,
        definition: PrivateWorkerDefinition,
        *,
        holder_id: str,
        operation_id: str,
        command_id: str,
        observed_at_ns: int,
        lease_duration_ns: int = DEFAULT_PRIVATE_WORKER_LEASE_NS,
        check_port: bool = True,
    ) -> PrivateWorkerSnapshot:
        if not isinstance(definition, PrivateWorkerDefinition):
            raise TypeError("definition must be a PrivateWorkerDefinition")
        holder = _id(holder_id, "holder_id")
        operation = _id(operation_id, "operation_id")
        command = _id(command_id, "command_id")
        _positive(lease_duration_ns, "lease_duration_ns")
        if not isinstance(check_port, bool):
            raise TypeError("check_port must be boolean")
        command_value = {
            "action": "reserve",
            "definition": definition.as_dict(),
            "holder_id": holder,
            "operation_id": operation,
            "lease_duration_ns": lease_duration_ns,
        }
        command_hash = self._command_hash(command_value)
        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                replay = self._replay(connection, command, command_hash)
                if replay is not None:
                    connection.execute("COMMIT")
                    return PrivateWorkerSnapshot.from_dict(replay)
                existing = self._worker(connection, definition.worker_id)
                if existing is not None and not (
                    existing.state == "stopped" and existing.cleanup_verified
                ):
                    raise PrivateWorkerConflict(
                        "private worker already has an active generation"
                    )
                if check_port and not self._port_available(
                    definition.host, definition.port
                ):
                    raise PrivateWorkerConflict("private worker endpoint is occupied")
                state = self._listener_state(connection)
                now = self._logical_now(state, observed_at_ns)
                # H1 fences generations per service/instance/capability, shared
                # by all workers offering that capability. A new worker must
                # advance that counter too, including after another releases.
                listener_identity = (
                    AGENT_ROCKO_SERVICE_ID, self.instance_id, definition.capability_id
                )
                generation = max(
                    0 if existing is None else existing.generation,
                    state.generations.get(listener_identity, 0),
                ) + 1
                lease_id = _internal_command_id(
                    "worker-lease", definition.worker_id, generation
                )
                lease = ListenerLease(
                    1,
                    AGENT_ROCKO_SERVICE_ID,
                    self.build_id,
                    self.instance_id,
                    definition.capability_id,
                    generation,
                    now + lease_duration_ns,
                    {"host": definition.host, "port": definition.port},
                )
                outcome, next_state = reserve_listener(
                    state,
                    lease_id,
                    holder,
                    lease,
                    now,
                )
                if not outcome.accepted:
                    raise PrivateWorkerConflict(
                        f"listener reservation failed: {outcome.reason}"
                    )
                snapshot = PrivateWorkerSnapshot(
                    PRIVATE_WORKER_SCHEMA_VERSION,
                    definition,
                    generation,
                    lease_id,
                    holder,
                    operation,
                    "reserved",
                    None,
                    None,
                    None,
                    observed_at_ns,
                    False,
                    None,
                )
                self._store_listener_state(connection, next_state)
                self._save_worker(connection, snapshot)
                self._record_command(
                    connection,
                    command,
                    command_hash,
                    snapshot.as_dict(),
                    observed_at_ns,
                )
                connection.execute("COMMIT")
            except BaseException:
                if connection.in_transaction:
                    connection.execute("ROLLBACK")
                raise
        self._emit("private_worker.reserved", snapshot, outcome="reserved")
        return snapshot

    def attach_process(
        self,
        worker_id: str,
        process: ContainedProcessRecord,
        *,
        expected_generation: int,
        command_id: str,
        observed_at_ns: int,
    ) -> PrivateWorkerSnapshot:
        if not isinstance(process, ContainedProcessRecord):
            raise TypeError("process must be a ContainedProcessRecord")
        return self._change(
            worker_id,
            expected_generation=expected_generation,
            command_id=command_id,
            observed_at_ns=observed_at_ns,
            action="attach_process",
            command_extra={"process": process.as_dict()},
            mutate=lambda current, _state, _now: (
                replace(
                    current,
                    state="process_live",
                    process=process,
                    updated_at_ns=observed_at_ns,
                ),
                _state,
            ),
        )

    def mark_ready(
        self,
        worker_id: str,
        *,
        expected_generation: int,
        command_id: str,
        observed_at_ns: int,
    ) -> PrivateWorkerSnapshot:
        def ready(
            current: PrivateWorkerSnapshot,
            state: InternalListenerAuthorityState,
            now: int,
        ) -> tuple[PrivateWorkerSnapshot, InternalListenerAuthorityState]:
            outcome, next_state = commit_listener(
                state,
                current.lease_id,
                current.holder_id,
                ReadyEvidence(current.lease_id, current.generation, now),
                now,
            )
            if not outcome.accepted:
                raise PrivateWorkerConflict(
                    f"listener readiness failed: {outcome.reason}"
                )
            return (
                replace(
                    current,
                    state="ready",
                    ready_observed_at_ns=observed_at_ns,
                    heartbeat_at_ns=observed_at_ns,
                    updated_at_ns=observed_at_ns,
                ),
                next_state,
            )

        return self._change(
            worker_id,
            expected_generation=expected_generation,
            command_id=command_id,
            observed_at_ns=observed_at_ns,
            action="mark_ready",
            command_extra={},
            mutate=ready,
        )

    def heartbeat(
        self,
        worker_id: str,
        *,
        expected_generation: int,
        command_id: str,
        observed_at_ns: int,
        lease_duration_ns: int = DEFAULT_PRIVATE_WORKER_LEASE_NS,
    ) -> PrivateWorkerSnapshot:
        _positive(lease_duration_ns, "lease_duration_ns")

        def renew(
            current: PrivateWorkerSnapshot,
            state: InternalListenerAuthorityState,
            now: int,
        ) -> tuple[PrivateWorkerSnapshot, InternalListenerAuthorityState]:
            reservation = state.reservations.get(current.lease_id)
            if reservation is None:
                raise PrivateWorkerListenerLeaseLost("worker listener reservation is missing")
            expiry = max(reservation.lease.expiry + 1, now + lease_duration_ns)
            outcome, next_state = renew_listener(
                state,
                current.lease_id,
                current.holder_id,
                expiry,
                now,
            )
            if not outcome.accepted:
                error = (PrivateWorkerListenerLeaseLost if outcome.reason in
                         {"lease_not_active", "unknown_lease"} else PrivateWorkerConflict)
                raise error(f"listener renewal failed: {outcome.reason}")
            return (
                replace(
                    current,
                    heartbeat_at_ns=observed_at_ns,
                    updated_at_ns=observed_at_ns,
                ),
                next_state,
            )

        return self._change(
            worker_id,
            expected_generation=expected_generation,
            command_id=command_id,
            observed_at_ns=observed_at_ns,
            action="heartbeat",
            command_extra={"lease_duration_ns": lease_duration_ns},
            mutate=renew,
        )

    def transition(
        self,
        worker_id: str,
        state: str,
        *,
        expected_generation: int,
        command_id: str,
        observed_at_ns: int,
        failure_code: str | None = None,
    ) -> PrivateWorkerSnapshot:
        if state not in PRIVATE_WORKER_STATES:
            raise ValueError("private-worker state is unsupported")
        if failure_code is not None:
            _id(failure_code, "failure_code")

        def mutate(
            current: PrivateWorkerSnapshot,
            listener_state: InternalListenerAuthorityState,
            _now: int,
        ) -> tuple[PrivateWorkerSnapshot, InternalListenerAuthorityState]:
            lease_loss_update = (current.state == state == "degraded"
                                 and failure_code == "worker.listener_lease_lost")
            if state not in _TRANSITIONS[current.state] and not lease_loss_update:
                raise PrivateWorkerConflict(
                    f"private-worker transition is illegal: {current.state}->{state}"
                )
            if state == "failed" and failure_code is None:
                raise ValueError("failed worker requires failure_code")
            return (
                replace(
                    current,
                    state=state,
                    updated_at_ns=observed_at_ns,
                    failure_code=failure_code,
                ),
                listener_state,
            )

        return self._change(
            worker_id,
            expected_generation=expected_generation,
            command_id=command_id,
            observed_at_ns=observed_at_ns,
            action="transition",
            command_extra={"state": state, "failure_code": failure_code},
            mutate=mutate,
        )

    def complete_stop(
        self,
        worker_id: str,
        *,
        expected_generation: int,
        command_id: str,
        observed_at_ns: int,
        cleanup_verified: bool,
        failure_code: str | None = None,
    ) -> PrivateWorkerSnapshot:
        if not isinstance(cleanup_verified, bool):
            raise TypeError("cleanup_verified must be boolean")

        def complete(
            current: PrivateWorkerSnapshot,
            state: InternalListenerAuthorityState,
            now: int,
        ) -> tuple[PrivateWorkerSnapshot, InternalListenerAuthorityState]:
            outcome, next_state = release_listener(
                state,
                current.lease_id,
                current.holder_id,
                now,
            )
            if not outcome.accepted and outcome.reason != "unknown_lease":
                raise PrivateWorkerConflict(
                    f"listener release failed: {outcome.reason}"
                )
            final_state = "stopped" if cleanup_verified else "failed"
            final_failure = failure_code
            if not cleanup_verified and final_failure is None:
                final_failure = "worker.cleanup_unverified"
            return (
                replace(
                    current,
                    state=final_state,
                    updated_at_ns=observed_at_ns,
                    cleanup_verified=cleanup_verified,
                    failure_code=final_failure,
                ),
                next_state,
            )

        return self._change(
            worker_id,
            expected_generation=expected_generation,
            command_id=command_id,
            observed_at_ns=observed_at_ns,
            action="complete_stop",
            command_extra={
                "cleanup_verified": cleanup_verified,
                "failure_code": failure_code,
            },
            mutate=complete,
        )

    def _change(
        self,
        worker_id: str,
        *,
        expected_generation: int,
        command_id: str,
        observed_at_ns: int,
        action: str,
        command_extra: Mapping[str, Any],
        mutate: Callable[
            [PrivateWorkerSnapshot, InternalListenerAuthorityState, int],
            tuple[PrivateWorkerSnapshot, InternalListenerAuthorityState],
        ],
    ) -> PrivateWorkerSnapshot:
        worker = _id(worker_id, "worker_id")
        _positive(expected_generation, "expected_generation")
        command = _id(command_id, "command_id")
        _positive(observed_at_ns, "observed_at_ns")
        command_value = {
            "action": action,
            "worker_id": worker,
            "expected_generation": expected_generation,
            **dict(command_extra),
        }
        command_hash = self._command_hash(command_value)
        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                replay = self._replay(connection, command, command_hash)
                if replay is not None:
                    connection.execute("COMMIT")
                    return PrivateWorkerSnapshot.from_dict(replay)
                current = self._worker(connection, worker)
                if current is None:
                    raise KeyError("private worker is missing")
                if current.generation != expected_generation:
                    raise PrivateWorkerConflict("private-worker generation mismatch")
                listener_state = self._listener_state(connection)
                now = self._logical_now(listener_state, observed_at_ns)
                accepted, next_listener = mutate(current, listener_state, now)
                if (
                    accepted.generation != current.generation
                    or accepted.worker_id != current.worker_id
                ):
                    raise PrivateWorkerIntegrityError(
                        "worker mutation changed immutable identity"
                    )
                self._store_listener_state(connection, next_listener)
                self._save_worker(connection, accepted)
                self._record_command(
                    connection,
                    command,
                    command_hash,
                    accepted.as_dict(),
                    observed_at_ns,
                )
                connection.execute("COMMIT")
            except BaseException:
                if connection.in_transaction:
                    connection.execute("ROLLBACK")
                raise
        self._emit(f"private_worker.{action}", accepted, outcome=accepted.state)
        return accepted

    def get(self, worker_id: str) -> PrivateWorkerSnapshot | None:
        with self._connection() as connection:
            return self._worker(connection, _id(worker_id, "worker_id"))

    def retain_generation(self, reference_id: str, worker_id: str, *, expected_generation: int) -> None:
        """Pin future stop proof before a durable operation submits external work.

        The caller must first persist its operation and release this reference
        only after durable terminal truth. Capacity refusal happens before work.
        """
        reference_id = _id(reference_id, "reference_id")
        worker_id = _id(worker_id, "worker_id")
        generation = _positive(expected_generation, "expected_generation")
        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                existing = connection.execute(
                    "SELECT worker_id,generation FROM private_worker_generation_holds WHERE reference_id=?",
                    (reference_id,),
                ).fetchone()
                if existing is not None:
                    if (existing["worker_id"], existing["generation"]) != (worker_id, generation):
                        raise PrivateWorkerConflict("generation reference was reused with different identity")
                else:
                    current = self._worker(connection, worker_id)
                    if (current is None or current.generation != generation
                            or current.state not in {"ready", "loaded", "busy"}):
                        raise PrivateWorkerConflict("generation is no longer ready for new work")
                    count = connection.execute("SELECT COUNT(*) FROM private_worker_generation_holds").fetchone()[0]
                    if count >= MAX_PRIVATE_WORKER_GENERATION_HOLDS:
                        raise PrivateWorkerConflict("unresolved worker-generation reference limit reached")
                    connection.execute("INSERT INTO private_worker_generation_holds VALUES (?,?,?,NULL)",
                                       (reference_id, worker_id, generation))
                connection.execute("COMMIT")
            except BaseException:
                if connection.in_transaction:
                    connection.execute("ROLLBACK")
                raise

    def release_generation(self, reference_id: str) -> None:
        """Forget only this operation's proof after its durable terminal result."""
        with self._connection() as connection:
            connection.execute("DELETE FROM private_worker_generation_holds WHERE reference_id=?",
                               (_id(reference_id, "reference_id"),))

    def confirmed_retired_generation(
        self, worker_id: str, *, expected_generation: int
    ) -> PrivateWorkerSnapshot | None:
        """Read an exact retained stop receipt before a same-ID H1 successor.

        Generation arithmetic alone is not proof. Operation-held receipts survive
        command pruning; older jobs fall back to the bounded journal. Missing
        proof fails closed. This lookup returns at most one bounded DTO;
        it does not rewrite history, query a process or release any ownership.
        """
        worker_id = _id(worker_id, "worker_id")
        generation = _positive(expected_generation, "expected_generation")
        markers = ('"worker_id":' + json.dumps(worker_id),
                   f'"generation":{generation},', '"state":"stopped"', '"cleanup_verified":true')
        with self._connection() as connection:
            connection.execute("BEGIN")
            current = self._worker(connection, worker_id)
            if current is None or current.generation <= generation:
                return None
            row = connection.execute(
                "SELECT stopped_snapshot_json AS response_json FROM private_worker_generation_holds "
                "WHERE worker_id=? AND generation=? AND stopped_snapshot_json IS NOT NULL LIMIT 1",
                (worker_id, generation),
            ).fetchone()
            if row is None:
                row = connection.execute(
                    "SELECT response_json FROM private_worker_commands "
                    "WHERE instr(CAST(response_json AS TEXT),?)>0 "
                    "AND instr(CAST(response_json AS TEXT),?)>0 "
                    "AND instr(CAST(response_json AS TEXT),?)>0 "
                    "AND instr(CAST(response_json AS TEXT),?)>0 "
                    "ORDER BY completed_at_ns DESC,command_id DESC LIMIT 1", markers,
                ).fetchone()
            if row is None:
                return None
            try:
                retired = PrivateWorkerSnapshot.from_dict(json.loads(bytes(row["response_json"])))
            except (TypeError, ValueError, KeyError) as exc:
                raise PrivateWorkerIntegrityError("stored retired worker receipt is invalid") from exc
            if (retired.worker_id != worker_id or retired.generation != generation
                    or retired.state != "stopped" or retired.cleanup_verified is not True
                    or retired.definition.capability_id != current.definition.capability_id
                    or retired.definition.component_id != current.definition.component_id):
                return None
            return retired

    def inventory_page(
        self,
        *,
        after_worker_id: str | None = None,
        limit: int = MAX_PRIVATE_WORKER_INVENTORY_PAGE,
    ) -> PrivateWorkerInventoryPage:
        """Read one worker keyset page and revision from one SQLite snapshot."""

        cursor = (
            None if after_worker_id is None else _id(after_worker_id, "after_worker_id")
        )
        if (
            isinstance(limit, bool)
            or not isinstance(limit, int)
            or not 1 <= limit <= MAX_PRIVATE_WORKER_INVENTORY_PAGE
        ):
            raise ValueError("private-worker inventory limit is invalid")
        where = (
            ""
            if cursor is None
            else " WHERE worker_id COLLATE BINARY > ? COLLATE BINARY"
        )
        parameters: tuple[str | int, ...] = (
            (limit + 1,) if cursor is None else (cursor, limit + 1)
        )
        with self._connection() as connection:
            connection.execute("BEGIN")
            try:
                metadata_rows = connection.execute(
                    "SELECT singleton,worker_collection_revision AS revision,"
                    "typeof(worker_collection_revision) AS revision_type "
                    "FROM private_worker_metadata ORDER BY singleton LIMIT 2"
                ).fetchall()
                if (
                    len(metadata_rows) != 1
                    or metadata_rows[0]["singleton"] != 1
                    or metadata_rows[0]["revision_type"] != "integer"
                    or not isinstance(metadata_rows[0]["revision"], int)
                    or not 1 <= metadata_rows[0]["revision"] <= _MAX_SQLITE_INTEGER
                ):
                    raise PrivateWorkerIntegrityError(
                        "private-worker inventory revision is invalid"
                    )
                rows = connection.execute(
                    "SELECT * FROM private_workers"
                    + where
                    + " ORDER BY worker_id COLLATE BINARY ASC LIMIT ?",
                    parameters,
                ).fetchall()
                revision = metadata_rows[0]["revision"]
                connection.execute("COMMIT")
            except BaseException:
                if connection.in_transaction:
                    connection.execute("ROLLBACK")
                raise
        selected_rows = rows[:limit]
        workers = tuple(self._snapshot_row(row) for row in selected_rows)
        next_worker_id = workers[-1].worker_id if workers else cursor
        return PrivateWorkerInventoryPage(
            revision=revision,
            after_worker_id=cursor,
            next_worker_id=next_worker_id,
            requested_limit=limit,
            workers=workers,
            has_more=len(rows) > limit,
        )

    def list(
        self, *, include_terminal: bool = True
    ) -> tuple[PrivateWorkerSnapshot, ...]:
        if not isinstance(include_terminal, bool):
            raise TypeError("include_terminal must be boolean")
        with self._connection() as connection:
            rows = connection.execute(
                "SELECT * FROM private_workers ORDER BY worker_id"
            ).fetchall()
        if len(rows) > MAX_PRIVATE_WORKERS:
            raise PrivateWorkerIntegrityError("private-worker result exceeds its bound")
        workers = tuple(self._snapshot_row(row) for row in rows)
        return (
            workers
            if include_terminal
            else tuple(
                worker
                for worker in workers
                if not (worker.state == "stopped" and worker.cleanup_verified)
            )
        )

    def discover(self, *, observed_at_ns: int) -> tuple[ListenerLease, ...]:
        with self._connection() as connection:
            state = self._listener_state(connection)
        now = self._logical_now(state, observed_at_ns)
        return discover_listeners(state, now)

    def snapshot(self, *, observed_at_ns: int) -> Mapping[str, Any]:
        """Return bounded authoritative worker/listener/process health metadata."""

        now = _positive(observed_at_ns, "observed_at_ns")
        workers = self.list()
        listeners = self.discover(observed_at_ns=now)
        state_counts: dict[str, int] = {}
        cleanup_pending = []
        for worker in workers:
            state_counts[worker.state] = state_counts.get(worker.state, 0) + 1
            if not (worker.state == "stopped" and worker.cleanup_verified):
                cleanup_pending.append(worker.worker_id)
        component_ids = sorted({worker.definition.component_id for worker in workers})
        process_count = sum(
            len(self.containment.active(component_id=component_id))
            for component_id in component_ids
        )
        with self._connection() as connection:
            command_count = int(
                connection.execute(
                    "SELECT COUNT(*) FROM private_worker_commands"
                ).fetchone()[0]
            )
        return {
            "schema_version": PRIVATE_WORKER_SCHEMA_VERSION,
            "build_id": self.build_id,
            "instance_id": self.instance_id,
            "worker_count": len(workers),
            "worker_state_counts": dict(sorted(state_counts.items())),
            "discoverable_listener_count": len(listeners),
            "active_process_count": process_count,
            "cleanup_pending_worker_ids": cleanup_pending,
            "retained_command_count": command_count,
            "observed_at_ns": now,
        }

    def integrity_check(self) -> Mapping[str, Any]:
        """Verify SQLite, metadata, bounded rows, hashes, and cross-authority identity."""

        with self._connection() as connection:
            if connection.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                raise PrivateWorkerIntegrityError(
                    "private-worker SQLite integrity check failed"
                )
            metadata = connection.execute(
                "SELECT *,typeof(schema_version) AS schema_version_type,"
                "typeof(worker_collection_revision) AS revision_type "
                "FROM private_worker_metadata WHERE singleton=1"
            ).fetchone()
            if (
                metadata is None
                or metadata["schema_version_type"] != "integer"
                or int(metadata["schema_version"])
                != PRIVATE_WORKER_STORE_SCHEMA_VERSION
                or metadata["revision_type"] != "integer"
                or not isinstance(metadata["worker_collection_revision"], int)
                or not 1
                <= metadata["worker_collection_revision"]
                <= _MAX_SQLITE_INTEGER
                or metadata["build_id"] != self.build_id
                or metadata["instance_id"] != self.instance_id
            ):
                raise PrivateWorkerIntegrityError(
                    "private-worker metadata binding failed"
                )
            listener_state = self._listener_state(connection)
            rows = connection.execute(
                "SELECT * FROM private_workers ORDER BY worker_id"
            ).fetchall()
            command_count = int(
                connection.execute(
                    "SELECT COUNT(*) FROM private_worker_commands"
                ).fetchone()[0]
            )
            holds = connection.execute(
                "SELECT * FROM private_worker_generation_holds LIMIT ?",
                (MAX_PRIVATE_WORKER_GENERATION_HOLDS + 1,),
            ).fetchall()
        if len(holds) > MAX_PRIVATE_WORKER_GENERATION_HOLDS:
            raise PrivateWorkerIntegrityError("private-worker generation reference limit exceeded")
        for hold in holds:
            try:
                _id(hold["reference_id"], "reference_id")
                _id(hold["worker_id"], "worker_id")
                _positive(hold["generation"], "generation")
                if hold["stopped_snapshot_json"] is not None:
                    proof = PrivateWorkerSnapshot.from_dict(json.loads(bytes(hold["stopped_snapshot_json"])))
                    if (proof.worker_id != hold["worker_id"] or proof.generation != hold["generation"]
                            or proof.state != "stopped" or not proof.cleanup_verified):
                        raise ValueError("generation proof identity does not match")
            except (TypeError, ValueError, KeyError) as exc:
                raise PrivateWorkerIntegrityError("stored generation reference is invalid") from exc
        if len(rows) > MAX_PRIVATE_WORKERS:
            raise PrivateWorkerIntegrityError("private-worker row limit exceeded")
        if command_count > MAX_PRIVATE_WORKER_COMMANDS:
            raise PrivateWorkerIntegrityError("private-worker command limit exceeded")
        workers = tuple(self._snapshot_row(row) for row in rows)
        worker_ids = {worker.worker_id for worker in workers}
        if len(worker_ids) != len(workers):
            raise PrivateWorkerIntegrityError("private-worker identity collision")
        active_process_keys: set[tuple[int, str]] = set()
        for worker in workers:
            if worker.process is not None:
                key = (worker.process.pid, worker.process.process_start_token)
                if key in active_process_keys and not worker.cleanup_verified:
                    raise PrivateWorkerIntegrityError(
                        "one process incarnation is owned by multiple workers"
                    )
                if not worker.cleanup_verified:
                    active_process_keys.add(key)
            reservation = listener_state.reservations.get(worker.lease_id)
            if (
                worker.state not in {"stopped", "failed", "quarantined"}
                and reservation is None
            ):
                raise PrivateWorkerIntegrityError(
                    "active worker is missing its listener reservation"
                )
        return {
            "schema_version": PRIVATE_WORKER_SCHEMA_VERSION,
            "status": "ok",
            "worker_count": len(workers),
            "listener_record_count": len(listener_state.reservations),
            "retained_command_count": command_count,
            "active_process_identity_count": len(active_process_keys),
            "worker_collection_revision": metadata["worker_collection_revision"],
        }

    def exact_process_is_live(self, snapshot: PrivateWorkerSnapshot) -> bool:
        """Observe fresh generation/containment/OS evidence; never change state."""
        current = self.get(snapshot.worker_id)
        process = snapshot.process
        if (current is None or current.generation != snapshot.generation or process is None
                or current.process is None or current.process.pid != process.pid
                or current.process.process_start_token != process.process_start_token):
            return False
        records = self.containment.active(component_id=current.definition.component_id)
        if (len(records) != 1 or records[0].pid != process.pid
                or records[0].process_start_token != process.process_start_token):
            return False
        observed = observe_process_identity(process.pid, observed_at_ns=max(time.time_ns(), 1), require_live=True)
        return observed.state == "running" and observed.process_start_token == process.process_start_token

    def _refuse_process_adoption(self, worker: PrivateWorkerSnapshot, observed_at_ns: int) -> None:
        current = self.get(worker.worker_id)
        if current is not None and current.generation == worker.generation and "degraded" in _TRANSITIONS[current.state]:
            self.transition(worker.worker_id, "degraded", expected_generation=worker.generation,
                command_id=_internal_command_id("reconcile-identity-unconfirmed", worker.worker_id,
                    worker.generation, self.recovery_epoch), observed_at_ns=observed_at_ns,
                failure_code="worker.process_identity_unconfirmed")

    def reconcile(
        self,
        readiness_probe: Callable[[PrivateWorkerSnapshot], bool],
        *,
        observed_at_ns: int,
        worker_ids: Sequence[str] | None = None,
    ) -> Mapping[str, Any]:
        if not callable(readiness_probe):
            raise TypeError("readiness_probe must be callable")
        selected = None
        if worker_ids is not None:
            if isinstance(worker_ids, (str, bytes, bytearray)) or not isinstance(
                worker_ids, Sequence
            ):
                raise TypeError("worker_ids must be a sequence or null")
            selected = {_id(value, "worker_id") for value in worker_ids}
            if len(selected) != len(worker_ids):
                raise ValueError("worker_ids must be unique")
        adopted: list[str] = []
        quarantined: list[str] = []
        for worker in self.list(include_terminal=False):
            if selected is not None and worker.worker_id not in selected:
                continue
            component_records = self.containment.active(
                component_id=worker.definition.component_id
            )
            active = None
            if len(component_records) == 1 and worker.process is not None:
                candidate = component_records[0]
                if (
                    candidate.pid == worker.process.pid
                    and candidate.process_start_token
                    == worker.process.process_start_token
                ):
                    active = candidate
            if active is not None and not self.exact_process_is_live(worker):
                self._refuse_process_adoption(worker, observed_at_ns)
                quarantined.append(worker.worker_id)
                continue
            try:
                ready = active is not None and bool(readiness_probe(worker))
            except Exception:
                ready = False
            if active is not None and not self.exact_process_is_live(worker):
                # A health reply cannot certify a process replaced during the
                # probe. Keep discovery closed without killing a replacement.
                self._refuse_process_adoption(worker, observed_at_ns)
                quarantined.append(worker.worker_id)
                continue
            if ready:
                try:
                    # A responding process does not revive an expired listener.
                    # Renew before publishing any recovered state, including
                    # degraded/process_live; a lost lease takes exact quarantine.
                    self.heartbeat(worker.worker_id, expected_generation=worker.generation,
                        command_id=_internal_command_id("reconcile-heartbeat", worker.worker_id,
                            worker.generation, self.recovery_epoch), observed_at_ns=observed_at_ns)
                except PrivateWorkerListenerLeaseLost:
                    ready = False
            if ready:
                current = worker
                if current.state in {
                    "ready",
                    "loading",
                    "loaded",
                    "busy",
                    "draining",
                    "unloading",
                }:
                    adopted.append(worker.worker_id)
                    continue
                if current.state == "degraded":
                    self.transition(
                        worker.worker_id,
                        "ready",
                        expected_generation=worker.generation,
                        command_id=_internal_command_id(
                            "reconcile-recovered",
                            worker.worker_id,
                            worker.generation,
                            self.recovery_epoch,
                        ),
                        observed_at_ns=observed_at_ns,
                    )
                    adopted.append(worker.worker_id)
                    continue
                # mark_ready commits worker and listener evidence together.
                # Never publish process_live before it can reject an expired lease.
                self.mark_ready(
                    worker.worker_id,
                    expected_generation=worker.generation,
                    command_id=_internal_command_id(
                        "reconcile-ready",
                        worker.worker_id,
                        worker.generation,
                        self.recovery_epoch,
                    ),
                    observed_at_ns=observed_at_ns,
                )
                adopted.append(worker.worker_id)
                continue
            for record in component_records:
                self.containment.stop_exact(record, observed_at_ns=observed_at_ns)
            self.complete_stop(
                worker.worker_id,
                expected_generation=worker.generation,
                command_id=_internal_command_id(
                    "reconcile-quarantine",
                    worker.worker_id,
                    worker.generation,
                    self.recovery_epoch,
                ),
                observed_at_ns=observed_at_ns,
                cleanup_verified=not self.containment.active(
                    component_id=worker.definition.component_id
                ),
                failure_code="worker.recovery_quarantined",
            )
            quarantined.append(worker.worker_id)
        return {
            "adopted_worker_ids": adopted,
            "quarantined_worker_ids": quarantined,
        }

    def stop_worker(
        self,
        worker_id: str,
        *,
        graceful_stop: Callable[[], Mapping[str, Any]] | None = None,
        observed_at_ns: int | None = None,
        expected_generation: int | None = None,
        contained_record: Any | None = None,
    ) -> PrivateWorkerStopReceipt:
        current = self.get(worker_id)
        if current is None:
            raise KeyError("private worker is missing")
        if expected_generation is not None and current.generation != expected_generation:
            raise PrivateWorkerConflict(
                f"private worker generation changed before stop ({current.generation} != {expected_generation})"
            )
        completed_at = (
            max(time.time_ns(), 1)
            if observed_at_ns is None
            else _positive(observed_at_ns, "observed_at_ns")
        )
        if current.state == "stopped":
            return PrivateWorkerStopReceipt(
                current.worker_id,
                current.generation,
                current.state,
                current.state,
                None,
                None,
                True,
                True,
                completed_at,
            )
        graceful_result: Mapping[str, Any] | None = None
        if graceful_stop is not None:
            if not current.definition.supports_graceful_stop:
                raise PrivateWorkerConflict("worker does not declare graceful stop")
            graceful_result = graceful_stop()
            if not isinstance(graceful_result, Mapping):
                raise TypeError("graceful stop must return an object")
        survivors = []
        # W19.5 review3 P1-2: when stopping an exact generation or contained record, only stop and verify that
        # exact process identity instead of sweeping unrelated containment records for the component. If an exact
        # generation has no attached process and no contained record, sweep nothing.
        exact_scoped = expected_generation is not None or contained_record is not None
        exact_target = contained_record if contained_record is not None else (
            current.process if expected_generation is not None else None
        )
        if exact_target is not None:
            target_key = (exact_target.pid, exact_target.process_start_token)
            active_records = self.containment.active(
                component_id=current.definition.component_id
            )
            component_records = [
                record for record in active_records
                if (record.pid, record.process_start_token) == target_key
            ]
            if not component_records and contained_record is not None:
                component_records = [contained_record]
        elif exact_scoped:
            target_key = None
            component_records = []
        else:
            target_key = None
            component_records = self.containment.active(
                component_id=current.definition.component_id
            )
        for process in component_records:
            _terminal, survivor = self.containment.stop_exact(
                process,
                observed_at_ns=completed_at,
            )
            if survivor is not None:
                survivors.append(survivor)
        if exact_scoped and target_key is None:
            remaining = []
        else:
            remaining = self.containment.active(
                component_id=current.definition.component_id
            )
            if target_key is not None:
                remaining = [
                    record for record in remaining
                    if (record.pid, record.process_start_token) == target_key
                ]
        cleanup_verified = not survivors and not remaining
        accepted = self.complete_stop(
            current.worker_id,
            expected_generation=current.generation,
            command_id=_internal_command_id(
                "stop-complete",
                current.worker_id,
                current.generation,
                completed_at,
            ),
            observed_at_ns=completed_at,
            cleanup_verified=cleanup_verified,
            failure_code=None if cleanup_verified else "worker.process_survived",
        )
        return PrivateWorkerStopReceipt(
            current.worker_id,
            current.generation,
            current.state,
            accepted.state,
            graceful_result,
            None if not survivors else survivors[0].pid,
            True,
            accepted.cleanup_verified,
            completed_at,
        )

    def shutdown(self, *, observed_at_ns: int | None = None) -> Mapping[str, Any]:
        now = (
            max(time.time_ns(), 1)
            if observed_at_ns is None
            else _positive(observed_at_ns, "observed_at_ns")
        )
        receipts = []
        workers = self.list(include_terminal=False)
        component_ids = {worker.definition.component_id for worker in workers}
        for worker in workers:
            receipts.append(
                self.stop_worker(worker.worker_id, observed_at_ns=now).as_dict()
            )
        listener_survivors = [
            lease.as_dict() for lease in self.discover(observed_at_ns=now)
        ]
        process_survivors = [
            record.as_dict()
            for component_id in sorted(component_ids)
            for record in self.containment.active(component_id=component_id)
        ]
        if listener_survivors or process_survivors:
            raise PrivateWorkerError(
                "private-worker shutdown left listeners or processes"
            )
        return {
            "worker_receipts": receipts,
            "listener_survivors": listener_survivors,
            "process_survivors": process_survivors,
            "clean": True,
        }


class PrivateWorkerHeartbeat:
    """Renew one ready listener while its exact process and probe remain healthy."""

    def __init__(
        self,
        authority: PrivateWorkerLifecycleAuthority,
        *,
        worker_id: str,
        generation: int,
        readiness_probe: Callable[[], bool],
        heartbeat_callback: Callable[[], None] | None = None,
        interval_seconds: float = DEFAULT_PRIVATE_WORKER_HEARTBEAT_SECONDS,
        failure_threshold: int = 3,
    ) -> None:
        if not isinstance(authority, PrivateWorkerLifecycleAuthority):
            raise TypeError("authority must be a PrivateWorkerLifecycleAuthority")
        self.authority = authority
        self.worker_id = _id(worker_id, "worker_id")
        self.generation = _positive(generation, "generation")
        if not callable(readiness_probe):
            raise TypeError("readiness_probe must be callable")
        self.readiness_probe = readiness_probe
        if heartbeat_callback is not None and not callable(heartbeat_callback):
            raise TypeError("heartbeat_callback must be callable or null")
        self.heartbeat_callback = heartbeat_callback
        if (
            isinstance(interval_seconds, bool)
            or not isinstance(interval_seconds, (int, float))
            or not 0.1 <= float(interval_seconds) <= 60
        ):
            raise ValueError("interval_seconds must be within [0.1, 60]")
        self.interval_seconds = float(interval_seconds)
        self.failure_threshold = _positive(failure_threshold, "failure_threshold")
        if self.failure_threshold > 100:
            raise ValueError("failure_threshold must not exceed 100")
        self._stop = threading.Event()
        self._lifecycle_lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._sequence = 0
        self._epoch = max(time.time_ns(), 1)
        self._last_error: str | None = None
        self._last_error_kind: str | None = None

    @property
    def running(self) -> bool:
        thread = self._thread
        return thread is not None and thread.is_alive()

    @property
    def last_error(self) -> str | None:
        return self._last_error

    @property
    def last_error_kind(self) -> str | None:
        """Fixed diagnostic label; never expose arbitrary exception text."""
        return self._last_error_kind

    def start(self) -> None:
        with self._lifecycle_lock:
            if self.running:
                return
            self._stop.clear()
            self._thread = threading.Thread(
                target=self._run,
                name=f"ar-worker-heartbeat-{self.worker_id}",
                daemon=True,
            )
            self._thread.start()

    def stop(self, *, join_timeout_seconds: float = 2.0) -> None:
        if (
            isinstance(join_timeout_seconds, bool)
            or not isinstance(join_timeout_seconds, (int, float))
            or not 0 <= float(join_timeout_seconds) <= 30
        ):
            raise ValueError("join_timeout_seconds must be within [0, 30]")
        with self._lifecycle_lock:
            self._stop.set()
            thread = self._thread
            if thread is None:
                return
            if thread is threading.current_thread():
                raise PrivateWorkerError("worker heartbeat cannot join itself")
            thread.join(float(join_timeout_seconds))
            if thread.is_alive():
                raise PrivateWorkerError("worker heartbeat survived shutdown")
            if self._thread is thread:
                self._thread = None

    def _exact_process_is_live(self, snapshot: PrivateWorkerSnapshot) -> bool:
        return self.authority.exact_process_is_live(snapshot)

    def _mark_degraded(self, snapshot: PrivateWorkerSnapshot, now: int,
                       *, failure_code: str = "worker.readiness_lost") -> None:
        if ("degraded" not in _TRANSITIONS[snapshot.state]
                and not (snapshot.state == "degraded" and failure_code == "worker.listener_lease_lost")):
            return
        self.authority.transition(
            self.worker_id,
            "degraded",
            expected_generation=self.generation,
            command_id=_internal_command_id(
                "heartbeat-degraded",
                self.worker_id,
                self.generation,
                self._sequence,
                self._epoch,
            ),
            observed_at_ns=now,
            failure_code=failure_code,
        )

    def _run(self) -> None:
        consecutive_failures = 0
        while not self._stop.wait(self.interval_seconds):
            now = max(time.time_ns(), 1)
            self._sequence += 1
            snapshot = None
            try:
                snapshot = self.authority.get(self.worker_id)
                if (
                    snapshot is None
                    or snapshot.generation != self.generation
                    or snapshot.state in _TERMINAL_WORKER_STATES
                ):
                    return
                if not self._exact_process_is_live(snapshot):
                    consecutive_failures += 1
                    if consecutive_failures < self.failure_threshold:
                        continue
                    self._mark_degraded(snapshot, now)
                    self._last_error = "worker readiness failed repeatedly"
                    self._last_error_kind = "process_identity"
                    # Unconfirmed identity is not cleanup evidence. Keep watching
                    # this generation without admitting work or renewing resources
                    # until exact process identity can be confirmed again.
                    continue
                # A temporarily unresponsive server still owns a physical process.
                # Keep its original listener/resource accounting alive; this does
                # not make it available for new work while health is degraded.
                self.authority.heartbeat(
                    self.worker_id,
                    expected_generation=self.generation,
                    command_id=_internal_command_id(
                        "heartbeat",
                        self.worker_id,
                        self.generation,
                        self._sequence,
                        self._epoch,
                    ),
                    observed_at_ns=now,
                )
                if self.heartbeat_callback is not None:
                    self.heartbeat_callback()
                healthy = self.readiness_probe()
                if not self._exact_process_is_live(snapshot):
                    self._mark_degraded(snapshot, now)
                    self._last_error = "worker process identity changed during readiness probe"
                    self._last_error_kind = "process_identity"
                    continue
                if not healthy:
                    consecutive_failures += 1
                    if consecutive_failures >= self.failure_threshold:
                        self._mark_degraded(snapshot, now)
                        self._last_error = "worker readiness failed repeatedly"
                        self._last_error_kind = "probe_failed"
                    continue
                current = self.authority.get(self.worker_id)
                if current is None or current.generation != self.generation or current.state in _TERMINAL_WORKER_STATES:
                    return
                if current.state == "degraded" and current.failure_code == "worker.readiness_lost":
                    self.authority.transition(self.worker_id, "ready", expected_generation=self.generation,
                        command_id=_internal_command_id("heartbeat-recovered", self.worker_id,
                            self.generation, self._sequence, self._epoch), observed_at_ns=now)
                consecutive_failures = 0
                self._last_error = None
                self._last_error_kind = None
            except PrivateWorkerListenerLeaseLost:
                self._last_error = "worker listener lease lost; collect outputs, then stop and restart the worker"
                self._last_error_kind = "listener_lease_lost"
                if snapshot is not None:
                    try:
                        self._mark_degraded(snapshot, now, failure_code="worker.listener_lease_lost")
                    except (OSError, sqlite3.Error, PrivateWorkerError, RuntimeError, ValueError):
                        # Keep trying to persist the fence; never revive the lease.
                        continue
                return
            except (OSError, sqlite3.Error, PrivateWorkerError, RuntimeError, ValueError, KeyError) as exc:
                consecutive_failures += 1
                self._last_error = f"{type(exc).__name__}: {exc}"
                self._last_error_kind = "storage_busy" if isinstance(exc, (OSError, sqlite3.Error)) else "monitor_error"
                if consecutive_failures >= self.failure_threshold:
                    if snapshot is not None:
                        try:
                            self._mark_degraded(snapshot, now)
                        except (OSError, sqlite3.Error, PrivateWorkerError, RuntimeError, ValueError):
                            pass
                    # The next cycle rechecks exact generation/process. A bounded
                    # probe or renewal failure must not abandon surviving resources.
                    continue


@dataclass
class PrivateWorkerShutdownParticipant:
    authority: PrivateWorkerLifecycleAuthority
    participant_id: str = "private-workers"

    def __post_init__(self) -> None:
        if not isinstance(self.authority, PrivateWorkerLifecycleAuthority):
            raise TypeError("authority must be a PrivateWorkerLifecycleAuthority")

    def stop(self) -> Mapping[str, Any]:
        return self.authority.shutdown()


__all__ = [
    "DEFAULT_PRIVATE_WORKER_HEARTBEAT_SECONDS",
    "DEFAULT_PRIVATE_WORKER_LEASE_NS",
    "MAX_PRIVATE_WORKERS",
    "MAX_PRIVATE_WORKER_COMMANDS",
    "MAX_PRIVATE_WORKER_INVENTORY_PAGE",
    "MAX_PRIVATE_WORKER_JSON_BYTES",
    "PRIVATE_WORKER_SCHEMA_VERSION",
    "PRIVATE_WORKER_STATES",
    "PRIVATE_WORKER_STORE_SCHEMA_VERSION",
    "PRIVATE_WORKER_WARM_POLICIES",
    "PrivateWorkerConflict",
    "PrivateWorkerDefinition",
    "PrivateWorkerError",
    "PrivateWorkerHeartbeat",
    "PrivateWorkerIntegrityError",
    "PrivateWorkerInventoryPage",
    "PrivateWorkerLifecycleAuthority",
    "PrivateWorkerShutdownParticipant",
    "PrivateWorkerSnapshot",
    "PrivateWorkerStopReceipt",
    "comfyui_worker_definition",
    "minimax_music3_worker_definition",
    "tts_gateway_worker_definition",
]
