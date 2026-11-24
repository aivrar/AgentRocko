"""Durable H2 activity leases for reusable creative-engine processes.

The global broker's process binding means that one lease owns a process until
that exact PID incarnation stops.  ComfyUI and TTS deliberately keep private
workers alive between jobs, so per-job accounting uses broker activity leases
instead.  Exact TTS job-to-worker PID observations are retained beside the
activity lease without falsely claiming that the job owns the reusable worker.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
import threading
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .global_resource_broker import (
    GlobalResourceBroker,
    GlobalResourceBrokerConflict,
    GlobalResourceLeaseRejected,
)
from .global_resource_contracts import (
    GLOBAL_RESOURCE_SCHEMA_VERSION,
    MAX_RESOURCE_LEASE_DURATION_NS,
    GlobalResourceLeaseReceipt,
    GlobalResourceRequest,
)
from .operation_debug_log import OperationDebugLog
from .process_identity import observe_process_identity
from .resource_contracts import AdmissionClass, ResourceVector


CREATIVE_RESOURCE_SCHEMA_VERSION = 1
MAX_CREATIVE_RESOURCE_RECORDS = 20_000
MAX_CREATIVE_WORKER_BINDINGS = 512
DEFAULT_CREATIVE_LEASE_DURATION_NS = 30 * 60 * 1_000_000_000
_CAPABILITIES = frozenset(
    {"comfy.workflows", "tts.synthesize", "vme.audio", "vme.beats"}
)
_ACTIVITY_KINDS = frozenset({"comfy_workflow", "media_job", "tts_job"})
_TERMINAL_EXTERNAL_STATES = frozenset({"cancelled", "completed", "failed"})


class CreativeResourceLeaseError(RuntimeError):
    """One creative operation could not maintain exact H2 ownership."""


class CreativeResourceAdmissionRejected(CreativeResourceLeaseError):
    """The global broker rejected a creative activity before submission."""


def _identifier(value: Any, field: str, *, maximum: int = 256) -> str:
    if (
        not isinstance(value, str)
        or not value
        or len(value.encode("utf-8")) > maximum
        or any(
            character
            not in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789._:/-"
            for character in value
        )
    ):
        raise ValueError(f"{field} must be a bounded opaque identifier")
    return value


def _positive(value: Any, field: str, *, maximum: int | None = None) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValueError(f"{field} must be a positive integer")
    if maximum is not None and value > maximum:
        raise ValueError(f"{field} exceeds its limit")
    return value


def _canonical_json(value: Mapping[str, Any]) -> bytes:
    return json.dumps(
        dict(value),
        ensure_ascii=False,
        allow_nan=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")


def creative_resource_request(
    *,
    capability_id: str,
    operation_id: str,
    workload_kind: str,
    owner_instance_id: str,
    requested: ResourceVector,
    submitted_at_ns: int,
    lease_duration_ns: int = DEFAULT_CREATIVE_LEASE_DURATION_NS,
    priority: int = 100,
    preemptible: bool = False,
) -> GlobalResourceRequest:
    """Build a deterministic request for one exact creative operation."""

    capability_id = _identifier(capability_id, "capability_id")
    if capability_id not in _CAPABILITIES:
        raise ValueError("capability_id is not a creative activity capability")
    operation_id = _identifier(operation_id, "operation_id")
    owner_instance_id = _identifier(owner_instance_id, "owner_instance_id")
    if not isinstance(requested, ResourceVector):
        raise TypeError("requested must be a ResourceVector")
    submitted_at_ns = _positive(submitted_at_ns, "submitted_at_ns")
    lease_duration_ns = _positive(
        lease_duration_ns,
        "lease_duration_ns",
        maximum=MAX_RESOURCE_LEASE_DURATION_NS,
    )
    digest = hashlib.sha256(
        _canonical_json(
            {
                "capability_id": capability_id,
                "operation_id": operation_id,
                "owner_instance_id": owner_instance_id,
                "requested": requested.as_dict(),
            }
        )
    ).hexdigest()
    prefix = {
        "comfy.workflows": "comfy",
        "tts.synthesize": "tts",
        "vme.audio": "vme-audio",
        "vme.beats": "vme-beats",
    }[capability_id]
    return GlobalResourceRequest(
        schema_version=GLOBAL_RESOURCE_SCHEMA_VERSION,
        request_id=f"creative-{prefix}-request-{digest}",
        operation_id=operation_id,
        workload_id=f"creative-{prefix}-job-{digest}",
        workload_kind=workload_kind,
        owner_instance_id=owner_instance_id,
        admission_class=AdmissionClass("batch"),
        requested=requested,
        submitted_at_ns=submitted_at_ns,
        lease_duration_ns=lease_duration_ns,
        priority=priority,
        preemptible=preemptible,
    )


def creative_activity_id(capability_id: str, operation_id: str) -> str:
    capability_id = _identifier(capability_id, "capability_id")
    operation_id = _identifier(operation_id, "operation_id")
    digest = hashlib.sha256(
        f"{capability_id}\0{operation_id}".encode("utf-8")
    ).hexdigest()
    return f"creative-job-{digest}"


@dataclass(frozen=True)
class CreativeResourceRecord:
    operation_id: str
    capability_id: str
    activity_kind: str
    activity_id: str
    request: GlobalResourceRequest
    receipt: GlobalResourceLeaseReceipt | None
    external_job_id: str | None
    status: str
    terminal_reason: str | None
    created_at_ns: int
    updated_at_ns: int

    def public_summary(self, *, exact_worker_bindings: int = 0) -> dict[str, Any]:
        receipt = self.receipt
        return {
            "authority": "agent-rocko.global-resource-broker/creative-activity-v1",
            "operation_id": self.operation_id,
            "capability_id": self.capability_id,
            "activity_kind": self.activity_kind,
            "activity_id": self.activity_id,
            "lease_id": None if receipt is None else receipt.lease_id,
            "fencing_token": None if receipt is None else receipt.fencing_token,
            "request_sha256": self.request.sha256(),
            "status": self.status,
            "external_job_attached": self.external_job_id is not None,
            "exact_worker_binding_count": exact_worker_bindings,
        }


class CreativeResourceLeaseAuthority:
    """Crash-safe activity leases shared by TTS and Comfy workflow authorities."""

    def __init__(
        self,
        path: str | Path,
        broker: GlobalResourceBroker,
        *,
        owner_instance_id: str,
        operation_log: OperationDebugLog | None = None,
    ) -> None:
        if not isinstance(broker, GlobalResourceBroker):
            raise TypeError("broker must be a GlobalResourceBroker")
        self.path = Path(path)
        self.broker = broker
        self.owner_instance_id = _identifier(owner_instance_id, "owner_instance_id")
        if operation_log is not None and not isinstance(
            operation_log, OperationDebugLog
        ):
            raise TypeError("operation_log must be OperationDebugLog or null")
        self.operation_log = operation_log
        self._lock = threading.RLock()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._initialize()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.path, timeout=30, isolation_level=None)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA busy_timeout=30000")
        connection.execute("PRAGMA foreign_keys=ON")
        return connection

    def _initialize(self) -> None:
        connection = self._connect()
        try:
            version = int(connection.execute("PRAGMA user_version").fetchone()[0])
            if version not in {0, CREATIVE_RESOURCE_SCHEMA_VERSION}:
                raise CreativeResourceLeaseError(
                    "unsupported creative-resource database schema"
                )
            connection.executescript(
                """
                BEGIN IMMEDIATE;
                CREATE TABLE IF NOT EXISTS creative_resource_operations (
                    operation_id TEXT PRIMARY KEY,
                    capability_id TEXT NOT NULL,
                    activity_kind TEXT NOT NULL,
                    activity_id TEXT NOT NULL UNIQUE,
                    request_json BLOB NOT NULL,
                    receipt_json BLOB,
                    external_job_id TEXT,
                    status TEXT NOT NULL CHECK (
                        status IN ('prepared','active','released')
                    ),
                    terminal_reason TEXT,
                    created_at_ns INTEGER NOT NULL CHECK (created_at_ns >= 1),
                    updated_at_ns INTEGER NOT NULL CHECK (updated_at_ns >= 1),
                    CHECK (
                        (status='released' AND terminal_reason IS NOT NULL) OR
                        (status!='released' AND terminal_reason IS NULL)
                    )
                );
                CREATE TABLE IF NOT EXISTS creative_resource_worker_bindings (
                    operation_id TEXT NOT NULL,
                    worker_id TEXT NOT NULL,
                    pid INTEGER NOT NULL CHECK (pid >= 1),
                    process_start_token TEXT NOT NULL,
                    first_assigned_at_ns INTEGER NOT NULL CHECK (first_assigned_at_ns >= 1),
                    last_assigned_at_ns INTEGER NOT NULL CHECK (last_assigned_at_ns >= 1),
                    released_at_ns INTEGER,
                    assignment_count INTEGER NOT NULL CHECK (assignment_count >= 1),
                    status TEXT NOT NULL CHECK (status IN ('active','released')),
                    verification TEXT NOT NULL CHECK (
                        verification IN ('exact_live','issuer_exact','exact_absent')
                    ),
                    PRIMARY KEY(operation_id,worker_id,pid,process_start_token),
                    FOREIGN KEY(operation_id)
                        REFERENCES creative_resource_operations(operation_id)
                );
                CREATE INDEX IF NOT EXISTS creative_resource_external_job
                    ON creative_resource_operations(capability_id,external_job_id);
                CREATE INDEX IF NOT EXISTS creative_resource_active
                    ON creative_resource_operations(status,operation_id);
                PRAGMA user_version=1;
                COMMIT;
                """
            )
            connection.execute("PRAGMA journal_mode=WAL")
            connection.execute("PRAGMA synchronous=FULL")
        except BaseException:
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            raise
        finally:
            connection.close()

    @staticmethod
    def _record(row: sqlite3.Row) -> CreativeResourceRecord:
        return CreativeResourceRecord(
            operation_id=str(row["operation_id"]),
            capability_id=str(row["capability_id"]),
            activity_kind=str(row["activity_kind"]),
            activity_id=str(row["activity_id"]),
            request=GlobalResourceRequest.from_json(bytes(row["request_json"])),
            receipt=(
                None
                if row["receipt_json"] is None
                else GlobalResourceLeaseReceipt.from_json(bytes(row["receipt_json"]))
            ),
            external_job_id=(
                None if row["external_job_id"] is None else str(row["external_job_id"])
            ),
            status=str(row["status"]),
            terminal_reason=(
                None if row["terminal_reason"] is None else str(row["terminal_reason"])
            ),
            created_at_ns=int(row["created_at_ns"]),
            updated_at_ns=int(row["updated_at_ns"]),
        )

    def _load(self, operation_id: str) -> CreativeResourceRecord:
        operation_id = _identifier(operation_id, "operation_id")
        connection = self._connect()
        try:
            row = connection.execute(
                "SELECT * FROM creative_resource_operations WHERE operation_id=?",
                (operation_id,),
            ).fetchone()
        finally:
            connection.close()
        if row is None:
            raise KeyError(operation_id)
        return self._record(row)

    def get(self, operation_id: str) -> CreativeResourceRecord | None:
        try:
            return self._load(operation_id)
        except KeyError:
            return None

    def admit(
        self,
        request: GlobalResourceRequest,
        *,
        capability_id: str,
        activity_kind: str,
        activity_id: str,
        now_ns: int,
    ) -> CreativeResourceRecord:
        if not isinstance(request, GlobalResourceRequest):
            raise TypeError("request must be a GlobalResourceRequest")
        capability_id = _identifier(capability_id, "capability_id")
        if capability_id not in _CAPABILITIES:
            raise ValueError("capability_id is unsupported")
        activity_kind = _identifier(activity_kind, "activity_kind")
        if activity_kind not in _ACTIVITY_KINDS:
            raise ValueError("activity_kind is unsupported")
        activity_id = _identifier(activity_id, "activity_id")
        now_ns = max(_positive(now_ns, "now_ns"), time.time_ns())
        if request.owner_instance_id != self.owner_instance_id:
            raise ValueError("resource request owner does not match this authority")
        expected_activity_id = creative_activity_id(capability_id, request.operation_id)
        if activity_id != expected_activity_id:
            raise ValueError("activity_id is not canonical for the operation")
        request_json = request.to_json()
        with self._lock:
            receipt: GlobalResourceLeaseReceipt | None = None
            connection = self._connect()
            try:
                connection.execute("BEGIN IMMEDIATE")
                row = connection.execute(
                    "SELECT * FROM creative_resource_operations WHERE operation_id=?",
                    (request.operation_id,),
                ).fetchone()
                if row is None:
                    connection.execute(
                        """
                        INSERT INTO creative_resource_operations(
                            operation_id,capability_id,activity_kind,activity_id,
                            request_json,receipt_json,external_job_id,status,
                            terminal_reason,created_at_ns,updated_at_ns
                        ) VALUES(?,?,?,?,?,NULL,NULL,'prepared',NULL,?,?)
                        """,
                        (
                            request.operation_id,
                            capability_id,
                            activity_kind,
                            activity_id,
                            request_json,
                            now_ns,
                            now_ns,
                        ),
                    )
                else:
                    existing = self._record(row)
                    if (
                        existing.capability_id != capability_id
                        or existing.activity_kind != activity_kind
                        or existing.activity_id != activity_id
                        or existing.request.to_json() != request_json
                    ):
                        raise CreativeResourceLeaseError(
                            "operation already owns different immutable resource input"
                        )
                    if existing.status == "released":
                        connection.execute("COMMIT")
                        return existing
                    if existing.status == "active":
                        if existing.receipt is None:
                            raise CreativeResourceLeaseError(
                                "active creative resource record has no broker receipt"
                            )
                        connection.execute("COMMIT")
                        return existing
                    receipt = existing.receipt
                connection.execute("COMMIT")
            except BaseException:
                if connection.in_transaction:
                    connection.execute("ROLLBACK")
                raise
            finally:
                connection.close()

            if receipt is None:
                outcome = self.broker.admit(request, now_ns=now_ns)
                if not outcome.admitted or outcome.receipt is None:
                    raise CreativeResourceAdmissionRejected(
                        outcome.reason
                        or "creative activity resource admission was rejected"
                    )
                receipt = outcome.receipt
                # Persist the fenced receipt before binding the activity.  A
                # crash after bind can then replay bind_activity idempotently;
                # a crash before this write remains recoverable from the
                # broker's deterministic request_id during release/shutdown.
                connection = self._connect()
                try:
                    connection.execute("BEGIN IMMEDIATE")
                    connection.execute(
                        """
                        UPDATE creative_resource_operations
                           SET receipt_json=?,updated_at_ns=?
                         WHERE operation_id=? AND status='prepared'
                        """,
                        (
                            receipt.to_json(),
                            max(time.time_ns(), now_ns),
                            request.operation_id,
                        ),
                    )
                    connection.execute("COMMIT")
                except BaseException as exc:
                    if connection.in_transaction:
                        connection.execute("ROLLBACK")
                    if isinstance(exc, (KeyboardInterrupt, SystemExit)):
                        raise
                    raise CreativeResourceLeaseError(
                        "creative activity receipt persistence failed"
                    ) from exc
                finally:
                    connection.close()
            try:
                self.broker.bind_activity(
                    receipt,
                    activity_kind=activity_kind,
                    activity_id=activity_id,
                    now_ns=max(time.time_ns(), now_ns),
                )
            except BaseException as exc:
                try:
                    self.release(
                        request.operation_id,
                        now_ns=max(time.time_ns(), now_ns),
                        reason="creative_activity_binding_failed",
                    )
                except Exception as cleanup_error:
                    if isinstance(exc, (KeyboardInterrupt, SystemExit)):
                        raise
                    raise CreativeResourceLeaseError(
                        "creative activity binding and cleanup failed"
                    ) from cleanup_error
                if isinstance(exc, (KeyboardInterrupt, SystemExit)):
                    raise
                raise CreativeResourceLeaseError(
                    "creative activity binding failed"
                ) from exc
            connection = self._connect()
            try:
                connection.execute("BEGIN IMMEDIATE")
                connection.execute(
                    """
                    UPDATE creative_resource_operations
                       SET status='active',updated_at_ns=?
                     WHERE operation_id=? AND status='prepared'
                    """,
                    (max(time.time_ns(), now_ns), request.operation_id),
                )
                row = connection.execute(
                    "SELECT * FROM creative_resource_operations WHERE operation_id=?",
                    (request.operation_id,),
                ).fetchone()
                connection.execute("COMMIT")
            except BaseException as exc:
                if connection.in_transaction:
                    connection.execute("ROLLBACK")
                if isinstance(exc, (KeyboardInterrupt, SystemExit)):
                    raise
                raise CreativeResourceLeaseError(
                    "creative activity activation persistence failed"
                ) from exc
            finally:
                connection.close()
        record = self._record(row)
        self._log("creative.resource.admitted", record, "admitted", {})
        return record

    def attach_external_job(
        self, operation_id: str, external_job_id: str, *, now_ns: int
    ) -> CreativeResourceRecord:
        operation_id = _identifier(operation_id, "operation_id")
        external_job_id = _identifier(external_job_id, "external_job_id")
        now_ns = max(_positive(now_ns, "now_ns"), time.time_ns())
        with self._lock:
            current = self._load(operation_id)
            if current.external_job_id not in {None, external_job_id}:
                raise CreativeResourceLeaseError(
                    "operation is already attached to another external job"
                )
            if current.external_job_id == external_job_id:
                return current
            connection = self._connect()
            try:
                connection.execute("BEGIN IMMEDIATE")
                connection.execute(
                    """
                    UPDATE creative_resource_operations
                       SET external_job_id=?,updated_at_ns=?
                     WHERE operation_id=?
                    """,
                    (external_job_id, now_ns, operation_id),
                )
                row = connection.execute(
                    "SELECT * FROM creative_resource_operations WHERE operation_id=?",
                    (operation_id,),
                ).fetchone()
                connection.execute("COMMIT")
            except BaseException:
                if connection.in_transaction:
                    connection.execute("ROLLBACK")
                raise
            finally:
                connection.close()
        attached = self._record(row)
        self._log(
            "creative.resource.external_job_attached",
            attached,
            "attached",
            {
                "external_job_id_sha256": hashlib.sha256(
                    external_job_id.encode("utf-8")
                ).hexdigest()
            },
        )
        return attached

    def record_worker_bindings(
        self,
        operation_id: str,
        bindings: Sequence[Mapping[str, Any]],
        *,
        now_ns: int,
    ) -> int:
        """Retain exact reusable-worker observations without broker PID ownership."""

        operation_id = _identifier(operation_id, "operation_id")
        now_ns = max(_positive(now_ns, "now_ns"), time.time_ns())
        if isinstance(bindings, (str, bytes)) or not isinstance(bindings, Sequence):
            raise TypeError("bindings must be a sequence")
        if len(bindings) > MAX_CREATIVE_WORKER_BINDINGS:
            raise CreativeResourceLeaseError("worker binding list exceeds its limit")
        record = self._load(operation_id)
        if record.capability_id != "tts.synthesize":
            raise CreativeResourceLeaseError(
                "exact worker observations are reserved for TTS jobs"
            )
        normalized: list[tuple[Any, ...]] = []
        for item in bindings:
            if not isinstance(item, Mapping):
                raise TypeError("worker binding must be an object")
            expected = {
                "worker_id",
                "pid",
                "process_start_token",
                "first_assigned_at_ns",
                "last_assigned_at_ns",
                "released_at_ns",
                "assignment_count",
                "status",
            }
            if set(item) != expected:
                raise ValueError("worker binding has an invalid shape")
            worker_id = _identifier(item["worker_id"], "worker_id")
            pid = _positive(item["pid"], "pid", maximum=4_294_967_295)
            token = _identifier(item["process_start_token"], "process_start_token")
            first = _positive(item["first_assigned_at_ns"], "first_assigned_at_ns")
            last = _positive(item["last_assigned_at_ns"], "last_assigned_at_ns")
            count = _positive(item["assignment_count"], "assignment_count")
            status = item["status"]
            if status not in {"active", "released"}:
                raise ValueError("worker binding status is invalid")
            released = item["released_at_ns"]
            if status == "active":
                if released is not None:
                    raise ValueError("active worker binding cannot be released")
                observation = observe_process_identity(pid, observed_at_ns=now_ns)
                if observation.exact_identity != (pid, token):
                    raise CreativeResourceLeaseError(
                        "active TTS worker identity cannot be verified"
                    )
                verification = "exact_live"
            else:
                released = _positive(released, "released_at_ns")
                observation = observe_process_identity(pid, observed_at_ns=now_ns)
                verification = (
                    "exact_absent" if observation.state == "absent" else "issuer_exact"
                )
            if not first <= last or (released is not None and released < last):
                raise ValueError("worker binding timestamps are not monotonic")
            normalized.append(
                (
                    operation_id,
                    worker_id,
                    pid,
                    token,
                    first,
                    last,
                    released,
                    count,
                    status,
                    verification,
                )
            )
        with self._lock:
            connection = self._connect()
            try:
                connection.execute("BEGIN IMMEDIATE")
                for values in normalized:
                    existing = connection.execute(
                        """
                        SELECT assignment_count,last_assigned_at_ns,released_at_ns,first_assigned_at_ns
                          FROM creative_resource_worker_bindings
                         WHERE operation_id=? AND worker_id=? AND pid=?
                           AND process_start_token=?
                        """,
                        values[:4],
                    ).fetchone()
                    if existing is not None and int(existing["first_assigned_at_ns"]) != values[4]:
                        raise CreativeResourceLeaseError("worker binding first assignment changed")
                    if existing is not None and (
                        values[7] < int(existing["assignment_count"])
                        or (values[7] == int(existing["assignment_count"])
                            and values[5] < int(existing["last_assigned_at_ns"]))
                    ):
                        # Monitor and UI polls may commit out of order. Keep
                        # the newer exact observation; don't block job release
                        # or lease renewal over an older read-only snapshot.
                        continue
                    if existing is not None and (
                        int(existing["last_assigned_at_ns"]) > values[5]
                        or (values[7] > int(existing["assignment_count"])
                            and values[5] == int(existing["last_assigned_at_ns"]))
                        or (
                            existing["released_at_ns"] is not None and values[6] is None
                            and not (values[7] > int(existing["assignment_count"])
                                     and values[5] >= int(existing["released_at_ns"]))
                        )
                        or (values[7] == int(existing["assignment_count"])
                            and existing["released_at_ns"] is not None and values[6] is not None
                            and int(existing["released_at_ns"]) != values[6])
                    ):
                        raise CreativeResourceLeaseError(
                            "worker binding observation regressed"
                        )
                    connection.execute(
                        """
                        INSERT INTO creative_resource_worker_bindings(
                            operation_id,worker_id,pid,process_start_token,
                            first_assigned_at_ns,last_assigned_at_ns,released_at_ns,
                            assignment_count,status,verification
                        ) VALUES(?,?,?,?,?,?,?,?,?,?)
                        ON CONFLICT(operation_id,worker_id,pid,process_start_token)
                        DO UPDATE SET
                            last_assigned_at_ns=excluded.last_assigned_at_ns,
                            released_at_ns=excluded.released_at_ns,
                            assignment_count=excluded.assignment_count,
                            status=excluded.status,
                            verification=excluded.verification
                        """,
                        values,
                    )
                connection.execute(
                    "UPDATE creative_resource_operations SET updated_at_ns=? WHERE operation_id=?",
                    (now_ns, operation_id),
                )
                connection.execute("COMMIT")
            except BaseException:
                if connection.in_transaction:
                    connection.execute("ROLLBACK")
                raise
            finally:
                connection.close()
        if normalized:
            self._log(
                "creative.resource.worker_bindings_observed",
                record,
                "observed",
                {
                    "binding_count": len(normalized),
                    "active_count": sum(
                        1 for item in normalized if item[8] == "active"
                    ),
                },
            )
        return len(normalized)

    def renew(self, operation_id: str, *, now_ns: int) -> CreativeResourceRecord:
        now_ns = max(_positive(now_ns, "now_ns"), time.time_ns())
        with self._lock:
            record = self._load(operation_id)
            if record.status != "active" or record.receipt is None:
                return record
            receipt = self.broker.renew(
                lease_id=record.receipt.lease_id,
                fencing_token=record.receipt.fencing_token,
                owner_instance_id=record.receipt.request.owner_instance_id,
                now_ns=now_ns,
                lease_duration_ns=record.request.lease_duration_ns,
            )
            connection = self._connect()
            try:
                connection.execute("BEGIN IMMEDIATE")
                connection.execute(
                    """
                    UPDATE creative_resource_operations
                       SET receipt_json=?,updated_at_ns=?
                     WHERE operation_id=? AND status='active'
                    """,
                    (receipt.to_json(), now_ns, record.operation_id),
                )
                row = connection.execute(
                    "SELECT * FROM creative_resource_operations WHERE operation_id=?",
                    (record.operation_id,),
                ).fetchone()
                connection.execute("COMMIT")
            except BaseException:
                if connection.in_transaction:
                    connection.execute("ROLLBACK")
                raise
            finally:
                connection.close()
        renewed = self._record(row)
        self._log(
            "creative.resource.renewed",
            renewed,
            "renewed",
            {
                "expires_at_ns": (
                    None if renewed.receipt is None else renewed.receipt.expires_at_ns
                )
            },
        )
        return renewed

    def renew_if_due(self, operation_id: str, *, now_ns: int) -> CreativeResourceRecord:
        """Renew only in the latter half of a lease to bound broker churn."""

        now_ns = max(_positive(now_ns, "now_ns"), time.time_ns())
        record = self._load(operation_id)
        if record.status != "active" or record.receipt is None:
            return record
        remaining = record.receipt.expires_at_ns - now_ns
        if remaining > max(record.request.lease_duration_ns // 2, 1):
            return record
        return self.renew(operation_id, now_ns=now_ns)

    def release(
        self, operation_id: str, *, now_ns: int, reason: str
    ) -> CreativeResourceRecord:
        now_ns = max(_positive(now_ns, "now_ns"), time.time_ns())
        if not isinstance(reason, str) or not reason or len(reason) > 512:
            raise ValueError("reason must be 1..512 characters")
        with self._lock:
            record = self._load(operation_id)
            if record.status == "released":
                return record
            receipt = record.receipt
            if receipt is None and record.status == "prepared":
                # The broker request ID is deterministic.  Resolve the narrow
                # crash window where admission committed but the local receipt
                # did not: an existing lease is returned idempotently; a newly
                # admitted lease is immediately released; a rejection proves
                # that no broker lease exists for this request.
                outcome = self.broker.admit(record.request, now_ns=now_ns)
                if outcome.admitted:
                    if outcome.receipt is None:
                        raise CreativeResourceLeaseError(
                            "broker admitted prepared activity without a receipt"
                        )
                    receipt = outcome.receipt
            if receipt is not None:
                binding_is_active = record.status == "active"
                if not binding_is_active:
                    binding_is_active = any(
                        binding.lease_id == receipt.lease_id
                        and binding.activity_kind == record.activity_kind
                        and binding.activity_id == record.activity_id
                        for binding in self.broker.activity_bindings(active_only=True)
                    )
                if binding_is_active:
                    self.broker.confirm_activity_stopped(
                        lease_id=receipt.lease_id,
                        fencing_token=receipt.fencing_token,
                        owner_instance_id=receipt.request.owner_instance_id,
                        operation_id=receipt.request.operation_id,
                        activity_kind=record.activity_kind,
                        activity_id=record.activity_id,
                        now_ns=now_ns,
                        reason=reason,
                    )
                self.broker.release(
                    lease_id=receipt.lease_id,
                    fencing_token=receipt.fencing_token,
                    owner_instance_id=receipt.request.owner_instance_id,
                    operation_id=receipt.request.operation_id,
                    now_ns=now_ns,
                    reason=reason,
                )
            connection = self._connect()
            try:
                connection.execute("BEGIN IMMEDIATE")
                connection.execute(
                    """
                    UPDATE creative_resource_operations
                       SET status='released',terminal_reason=?,updated_at_ns=?
                     WHERE operation_id=?
                    """,
                    (reason, now_ns, record.operation_id),
                )
                row = connection.execute(
                    "SELECT * FROM creative_resource_operations WHERE operation_id=?",
                    (record.operation_id,),
                ).fetchone()
                connection.execute("COMMIT")
            except BaseException:
                if connection.in_transaction:
                    connection.execute("ROLLBACK")
                raise
            finally:
                connection.close()
        released = self._record(row)
        self._log(
            "creative.resource.released",
            released,
            "released",
            {"reason": reason},
        )
        return released

    def observe_external_status(
        self,
        operation_id: str,
        status: str,
        *,
        now_ns: int,
        worker_bindings: Sequence[Mapping[str, Any]] = (),
    ) -> CreativeResourceRecord:
        if not isinstance(status, str) or not status or len(status) > 64:
            raise ValueError("external status must be bounded text")
        record = self._load(operation_id)
        if worker_bindings:
            self.record_worker_bindings(operation_id, worker_bindings, now_ns=now_ns)
        if record.status == "released":
            return record
        if status.casefold() in _TERMINAL_EXTERNAL_STATES:
            return self.release(
                operation_id,
                now_ns=now_ns,
                reason=f"external_{status.casefold()}_confirmed",
            )
        return self.renew_if_due(operation_id, now_ns=now_ns)

    def worker_binding_count(self, operation_id: str) -> int:
        operation_id = _identifier(operation_id, "operation_id")
        connection = self._connect()
        try:
            return int(
                connection.execute(
                    """
                    SELECT COUNT(*) FROM creative_resource_worker_bindings
                     WHERE operation_id=?
                    """,
                    (operation_id,),
                ).fetchone()[0]
            )
        finally:
            connection.close()

    def public_summary(self, operation_id: str) -> Mapping[str, Any]:
        record = self._load(operation_id)
        summary = record.public_summary(
            exact_worker_bindings=self.worker_binding_count(operation_id)
        )
        # Fencing tokens are internal mutation authority, never public API data.
        summary.pop("fencing_token", None)
        return summary

    def active_records(
        self, *, limit: int = MAX_CREATIVE_RESOURCE_RECORDS
    ) -> tuple[CreativeResourceRecord, ...]:
        limit = _positive(limit, "limit", maximum=MAX_CREATIVE_RESOURCE_RECORDS)
        connection = self._connect()
        try:
            rows = connection.execute(
                """
                SELECT * FROM creative_resource_operations
                 WHERE status!='released' ORDER BY operation_id LIMIT ?
                """,
                (limit + 1,),
            ).fetchall()
        finally:
            connection.close()
        if len(rows) > limit:
            raise CreativeResourceLeaseError(
                "active creative resource inventory exceeds its limit"
            )
        return tuple(self._record(row) for row in rows)

    def active_record_page(
        self,
        *,
        capability_id: str | None = None,
        after_operation_id: str | None = None,
        limit: int = 128,
    ) -> tuple[CreativeResourceRecord, ...]:
        if capability_id is not None:
            capability_id = _identifier(capability_id, "capability_id")
            if capability_id not in _CAPABILITIES:
                raise ValueError("capability_id is unsupported")
        if after_operation_id is not None:
            after_operation_id = _identifier(after_operation_id, "after_operation_id")
        limit = _positive(limit, "limit", maximum=512)
        clauses = ["status!='released'"]
        parameters: list[Any] = []
        if capability_id is not None:
            clauses.append("capability_id=?")
            parameters.append(capability_id)
        if after_operation_id is not None:
            clauses.append("operation_id>?")
            parameters.append(after_operation_id)
        parameters.append(limit)
        connection = self._connect()
        try:
            rows = connection.execute(
                "SELECT * FROM creative_resource_operations WHERE "
                + " AND ".join(clauses)
                + " ORDER BY operation_id LIMIT ?",
                tuple(parameters),
            ).fetchall()
        finally:
            connection.close()
        return tuple(self._record(row) for row in rows)

    def shutdown(self) -> Mapping[str, Any]:
        """Release logical jobs after private-worker participants have stopped."""

        released: list[str] = []
        errors: list[dict[str, str]] = []
        for record in self.active_records():
            try:
                self.release(
                    record.operation_id,
                    now_ns=max(time.time_ns(), 1),
                    reason="product_shutdown_after_private_worker_stop",
                )
                released.append(record.operation_id)
            except (
                CreativeResourceLeaseError,
                GlobalResourceBrokerConflict,
                GlobalResourceLeaseRejected,
                KeyError,
                OSError,
                sqlite3.Error,
                TypeError,
                ValueError,
            ) as exc:
                errors.append(
                    {
                        "operation_id": record.operation_id,
                        "error_type": type(exc).__name__,
                    }
                )
        remaining = [record.operation_id for record in self.active_records()]
        if errors or remaining:
            raise CreativeResourceLeaseError(
                "creative resource shutdown left active activity leases"
            )
        return {
            "released_operation_ids": released,
            "released_count": len(released),
            "active_survivors": remaining,
            "clean": True,
        }

    def _log(
        self,
        event_type: str,
        record: CreativeResourceRecord,
        outcome: str,
        details: Mapping[str, Any],
    ) -> None:
        if self.operation_log is None:
            return
        self.operation_log.emit(
            level="INFO",
            event_type=event_type,
            component="creator.resources",
            message="Advanced one durable creative activity resource lease.",
            correlation={
                "operation_id": record.operation_id,
                "capability_id": record.capability_id,
                "lease_id": (
                    None if record.receipt is None else record.receipt.lease_id
                ),
            },
            details=details,
            outcome=outcome,
            durable=True,
        )


@dataclass
class CreativeResourceShutdownParticipant:
    authority: CreativeResourceLeaseAuthority
    participant_id: str = "resource-creative-activities"

    def __post_init__(self) -> None:
        if not isinstance(self.authority, CreativeResourceLeaseAuthority):
            raise TypeError("authority must be CreativeResourceLeaseAuthority")

    def stop(self) -> Mapping[str, Any]:
        return self.authority.shutdown()


__all__ = [
    "CREATIVE_RESOURCE_SCHEMA_VERSION",
    "DEFAULT_CREATIVE_LEASE_DURATION_NS",
    "CreativeResourceAdmissionRejected",
    "CreativeResourceLeaseAuthority",
    "CreativeResourceLeaseError",
    "CreativeResourceRecord",
    "CreativeResourceShutdownParticipant",
    "creative_activity_id",
    "creative_resource_request",
]
