"""Exact AR distro process containment registry and shutdown coordination."""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import signal
import sqlite3
import subprocess
import sys
import threading
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

from .operation_debug_log import OperationDebugLog
from .process_identity import (
    ProcessIdentityObservation, observe_process_identity,
    observe_unreaped_child_exit, signal_owned_child_group, process_group_execution_absent,
)


_POPEN_TYPE = subprocess.Popen

DISTRO_CONTAINMENT_SCHEMA_VERSION = 1
MAX_CONTAINED_PROCESSES = 4_096
SLOW_SHUTDOWN_PARTICIPANT_SECONDS = 2
MAX_SHUTDOWN_PARTICIPANTS = 256
MAX_CONTAINED_ARGUMENTS = 256
MAX_CONTAINED_ARGUMENT_BYTES = 32_768
MAX_CGROUP_PROCS_BYTES = 65_536
MAX_DISTRO_SHUTDOWN_RECEIPT_BYTES = 4 * 1024 * 1024
MAX_SHUTDOWN_PARTICIPANT_RESULT_BYTES = 64 * 1024
CONTAINED_PROCESS_STATUSES = (
    "active",
    "exited",
    "stopped",
    "identity_reused",
    "inaccessible",
)

_ID = re.compile(r"\A[A-Za-z0-9][A-Za-z0-9._:/-]{0,255}\Z")


class DistroContainmentError(RuntimeError):
    """Base distro containment failure."""


class DistroShutdownIncomplete(DistroContainmentError):
    """Raised when a participant or exact process survives shutdown."""


def _identifier(value: Any, field: str) -> str:
    if not isinstance(value, str) or _ID.fullmatch(value) is None:
        raise ValueError(f"{field} must be a bounded opaque identifier")
    return value


def _positive(value: Any, field: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValueError(f"{field} must be a positive integer")
    return value


def _bounded_argv(value: Sequence[str]) -> tuple[str, ...]:
    if isinstance(value, (str, bytes, bytearray)) or not isinstance(value, Sequence):
        raise TypeError("argv must be an array")
    argv = tuple(value)
    if not argv or len(argv) > MAX_CONTAINED_ARGUMENTS:
        raise ValueError("argv count is outside its bound")
    if any(not isinstance(item, str) or not item or "\0" in item for item in argv):
        raise ValueError("argv contains an invalid argument")
    if sum(len(item.encode("utf-8")) for item in argv) > MAX_CONTAINED_ARGUMENT_BYTES:
        raise ValueError("argv exceeds its byte limit")
    return argv


def _bounded_participant_result(value: Mapping[str, Any]) -> Mapping[str, Any]:
    """Return strict JSON without turning successful cleanup into a false failure.

    Participants may own many private workers.  Their complete stop receipt can be
    larger than the coordinator's per-participant persistence bound even though
    cleanup succeeded.  Persist an integrity-preserving summary in that case; the
    participant remains successful and its own authority retains detailed records.
    """

    try:
        encoded = json.dumps(
            dict(value),
            ensure_ascii=False,
            allow_nan=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
    except (TypeError, ValueError) as error:
        raise TypeError("participant result must contain strict JSON values") from error
    if len(encoded) <= MAX_SHUTDOWN_PARTICIPANT_RESULT_BYTES:
        decoded = json.loads(encoded)
        if not isinstance(decoded, Mapping):
            raise TypeError("participant result must be an object")
        return decoded
    return {
        "bounded_summary": True,
        "detail_authority": "participant",
        "original_size_bytes": len(encoded),
        "original_sha256": hashlib.sha256(encoded).hexdigest(),
    }


@dataclass(frozen=True)
class ContainedProcessRecord:
    schema_version: int
    distro_instance_id: str
    component_id: str
    operation_id: str
    pid: int
    process_start_token: str
    process_group_id: int
    status: str
    registered_at_ns: int
    terminal_at_ns: int | None
    terminal_reason: str | None

    def __post_init__(self) -> None:
        if self.schema_version != DISTRO_CONTAINMENT_SCHEMA_VERSION:
            raise ValueError("schema_version is unsupported")
        for field in ("distro_instance_id", "component_id", "operation_id"):
            _identifier(getattr(self, field), field)
        _positive(self.pid, "pid")
        _identifier(self.process_start_token, "process_start_token")
        _positive(self.process_group_id, "process_group_id")
        if self.status not in CONTAINED_PROCESS_STATUSES:
            raise ValueError("contained process status is unsupported")
        _positive(self.registered_at_ns, "registered_at_ns")
        if self.terminal_at_ns is not None:
            _positive(self.terminal_at_ns, "terminal_at_ns")
        if self.terminal_reason is not None and (
            not isinstance(self.terminal_reason, str)
            or not self.terminal_reason
            or len(self.terminal_reason) > 512
        ):
            raise ValueError("terminal_reason must be bounded text or null")
        if self.status == "active":
            if self.terminal_at_ns is not None or self.terminal_reason is not None:
                raise ValueError("active process cannot have terminal fields")
        elif self.terminal_at_ns is None or self.terminal_reason is None:
            raise ValueError("terminal process requires time and reason")

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "distro_instance_id": self.distro_instance_id,
            "component_id": self.component_id,
            "operation_id": self.operation_id,
            "pid": self.pid,
            "process_start_token": self.process_start_token,
            "process_group_id": self.process_group_id,
            "status": self.status,
            "registered_at_ns": self.registered_at_ns,
            "terminal_at_ns": self.terminal_at_ns,
            "terminal_reason": self.terminal_reason,
        }


@dataclass(frozen=True)
class DistroShutdownReceipt:
    schema_version: int
    shutdown_id: str
    distro_instance_id: str
    participant_results: tuple[Mapping[str, Any], ...]
    process_results: tuple[ContainedProcessRecord, ...]
    survivors: tuple[ContainedProcessRecord, ...]
    cgroup_survivor_pids: tuple[int, ...]
    started_at_ns: int
    completed_at_ns: int
    clean: bool

    def __post_init__(self) -> None:
        if self.schema_version != DISTRO_CONTAINMENT_SCHEMA_VERSION:
            raise ValueError("schema_version is unsupported")
        _identifier(self.shutdown_id, "shutdown_id")
        _identifier(self.distro_instance_id, "distro_instance_id")
        if len(self.participant_results) > MAX_SHUTDOWN_PARTICIPANTS:
            raise ValueError("participant_results exceeds its bound")
        participant_ids: list[str] = []
        for result in self.participant_results:
            if not isinstance(result, Mapping) or set(result) != {
                "participant_id",
                "ok",
                "result",
                "error_type",
            }:
                raise ValueError("participant result has an invalid shape")
            participant_ids.append(
                _identifier(result["participant_id"], "participant_id")
            )
            if not isinstance(result["ok"], bool):
                raise TypeError("participant result ok must be boolean")
            if result["ok"]:
                if (
                    not isinstance(result["result"], Mapping)
                    or result["error_type"] is not None
                ):
                    raise ValueError("successful participant result is invalid")
                try:
                    encoded_result = json.dumps(
                        dict(result["result"]),
                        ensure_ascii=False,
                        allow_nan=False,
                        sort_keys=True,
                        separators=(",", ":"),
                    ).encode("utf-8")
                except (TypeError, ValueError) as error:
                    raise ValueError(
                        "participant result must contain strict JSON values"
                    ) from error
                if len(encoded_result) > MAX_SHUTDOWN_PARTICIPANT_RESULT_BYTES:
                    raise ValueError("participant result exceeds its byte limit")
            elif result["result"] is not None or not isinstance(
                result["error_type"], str
            ):
                raise ValueError("failed participant result is invalid")
        if len(participant_ids) != len(set(participant_ids)):
            raise ValueError("participant results must be unique")
        for field in ("process_results", "survivors"):
            records = getattr(self, field)
            if len(records) > MAX_CONTAINED_PROCESSES or any(
                not isinstance(item, ContainedProcessRecord) for item in records
            ):
                raise ValueError(
                    f"{field} exceeds its bound or contains invalid values"
                )
        cgroup_pids = tuple(
            sorted(
                _positive(pid, "cgroup survivor pid")
                for pid in self.cgroup_survivor_pids
            )
        )
        if len(cgroup_pids) > MAX_CONTAINED_PROCESSES or len(cgroup_pids) != len(
            set(cgroup_pids)
        ):
            raise ValueError(
                "cgroup_survivor_pids exceeds its bound or contains duplicates"
            )
        object.__setattr__(self, "cgroup_survivor_pids", cgroup_pids)
        _positive(self.started_at_ns, "started_at_ns")
        _positive(self.completed_at_ns, "completed_at_ns")
        if self.completed_at_ns < self.started_at_ns:
            raise ValueError("completed_at_ns precedes started_at_ns")
        if not isinstance(self.clean, bool):
            raise TypeError("clean must be a boolean")
        participant_failed = any(not item["ok"] for item in self.participant_results)
        if self.clean != (
            not participant_failed and not self.survivors and not cgroup_pids
        ):
            raise ValueError("clean disagrees with shutdown results")

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "shutdown_id": self.shutdown_id,
            "distro_instance_id": self.distro_instance_id,
            "participant_results": [dict(item) for item in self.participant_results],
            "process_results": [item.as_dict() for item in self.process_results],
            "survivors": [item.as_dict() for item in self.survivors],
            "cgroup_survivor_pids": list(self.cgroup_survivor_pids),
            "started_at_ns": self.started_at_ns,
            "completed_at_ns": self.completed_at_ns,
            "clean": self.clean,
        }


class DistroShutdownParticipant(Protocol):
    participant_id: str

    def stop(self) -> Mapping[str, Any]: ...


class ProcessContainmentBackend(Protocol):
    """A narrow leaf-containment boundary used in addition to exact PID identity."""

    def attach(self, pid: int) -> None: ...

    def force_stop(self) -> None: ...

    def process_ids(self) -> tuple[int, ...]: ...


class LinuxCgroupV2Containment:
    """Own one explicit, pre-created cgroup-v2 leaf for AR child workloads."""

    def __init__(self, cgroup_path: str | Path) -> None:
        if not sys.platform.startswith("linux"):
            raise DistroContainmentError("cgroup-v2 containment requires Linux")
        self.cgroup_path = Path(os.path.abspath(os.fspath(cgroup_path)))
        if self.cgroup_path == Path("/sys/fs/cgroup"):
            raise DistroContainmentError("the cgroup-v2 root cannot be a workload leaf")
        if self.cgroup_path.is_symlink() or not self.cgroup_path.is_dir():
            raise DistroContainmentError(
                "cgroup_path must be a real pre-created directory"
            )
        self.procs_path = self.cgroup_path / "cgroup.procs"
        self.kill_path = self.cgroup_path / "cgroup.kill"
        if not self.procs_path.exists() or not self.kill_path.exists():
            raise DistroContainmentError(
                "cgroup-v2 leaf requires cgroup.procs and atomic cgroup.kill"
            )

    @staticmethod
    def _write_control(path: Path, value: bytes) -> None:
        descriptor = os.open(
            path,
            os.O_WRONLY | getattr(os, "O_BINARY", 0),
        )
        try:
            written = os.write(descriptor, value)
            if written != len(value):
                raise DistroContainmentError("partial cgroup control write")
        finally:
            os.close(descriptor)

    def attach(self, pid: int) -> None:
        _positive(pid, "pid")
        self._write_control(self.procs_path, f"{pid}\n".encode("ascii"))

    def force_stop(self) -> None:
        self._write_control(self.kill_path, b"1\n")

    def process_ids(self) -> tuple[int, ...]:
        descriptor = os.open(self.procs_path, os.O_RDONLY)
        try:
            payload = os.read(descriptor, MAX_CGROUP_PROCS_BYTES + 1)
        finally:
            os.close(descriptor)
        if len(payload) > MAX_CGROUP_PROCS_BYTES:
            raise DistroContainmentError("cgroup process list exceeds its byte limit")
        result: list[int] = []
        for line in payload.splitlines():
            if not line.isdigit():
                raise DistroContainmentError("cgroup process list is malformed")
            result.append(_positive(int(line), "cgroup pid"))
        normalized = tuple(sorted(set(result)))
        if len(normalized) > MAX_CONTAINED_PROCESSES:
            raise DistroContainmentError("cgroup process count exceeds its bound")
        return normalized


@dataclass
class ModelHarnessShutdownParticipant:
    runtime: Any
    participant_id: str = "model-harness"

    def stop(self) -> Mapping[str, Any]:
        count = self.runtime.stop_active()
        return {"stopped_active_exchanges": count}


class DistroProcessContainment:
    """Durable exact-incarnation registry; H2 remains resource authority."""

    def __init__(
        self,
        database_path: str | Path,
        *,
        distro_instance_id: str,
        operation_log: OperationDebugLog | None = None,
        backend: ProcessContainmentBackend | None = None,
    ) -> None:
        self.database_path = Path(os.path.abspath(os.fspath(database_path)))
        self.distro_instance_id = _identifier(distro_instance_id, "distro_instance_id")
        if operation_log is not None and not isinstance(
            operation_log, OperationDebugLog
        ):
            raise TypeError("operation_log must be an OperationDebugLog or null")
        self.operation_log = operation_log
        if backend is not None and not all(
            callable(getattr(backend, name, None))
            for name in ("attach", "force_stop", "process_ids")
        ):
            raise TypeError("backend must provide attach, force_stop, and process_ids")
        self.backend = backend
        # A stored clean receipt belongs to an earlier process until this
        # containment owner has itself completed shutdown. Never infer current
        # cleanup from a reused distro ID or from wall-clock ordering.
        self._completed_shutdown_receipt: DistroShutdownReceipt | None = None
        self._owned_process_lock = threading.RLock()
        self._owned_processes: dict[tuple[int, str], subprocess.Popen[bytes]] = {}
        # Slots include launches in progress and failed launches whose exit
        # could not be confirmed. Never evict an unresolved owned handle.
        self._launch_slots: dict[object, subprocess.Popen[bytes] | None] = {}
        self.database_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        self._initialize()

    def _emit(
        self,
        *,
        level: str,
        event_type: str,
        message: str,
        correlation: Mapping[str, Any] | None = None,
        details: Mapping[str, Any] | None = None,
        outcome: str | None = None,
        durable: bool = False,
    ) -> None:
        if self.operation_log is None:
            return
        self.operation_log.emit(
            level=level,
            event_type=event_type,
            component="distro.containment",
            message=message,
            correlation={
                "distro_instance_id": self.distro_instance_id,
                **dict(correlation or {}),
            },
            details=details,
            outcome=outcome,
            durable=durable,
        )

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(
            self.database_path, timeout=5, isolation_level=None
        )
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA busy_timeout=5000")
        return connection

    def _initialize(self) -> None:
        connection = self._connect()
        try:
            connection.execute("PRAGMA journal_mode=DELETE")
            connection.execute("PRAGMA synchronous=FULL")
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS distro_containment_metadata (
                    distro_instance_id TEXT PRIMARY KEY,
                    schema_version INTEGER NOT NULL,
                    shutting_down INTEGER NOT NULL CHECK(shutting_down IN (0,1))
                );
                CREATE TABLE IF NOT EXISTS distro_contained_processes (
                    distro_instance_id TEXT NOT NULL,
                    pid INTEGER NOT NULL,
                    process_start_token TEXT NOT NULL,
                    component_id TEXT NOT NULL,
                    operation_id TEXT NOT NULL,
                    process_group_id INTEGER NOT NULL,
                    status TEXT NOT NULL,
                    registered_at_ns INTEGER NOT NULL,
                    terminal_at_ns INTEGER,
                    terminal_reason TEXT,
                    PRIMARY KEY(distro_instance_id,pid,process_start_token)
                );
                CREATE TABLE IF NOT EXISTS distro_shutdown_receipts (
                    shutdown_id TEXT PRIMARY KEY,
                    distro_instance_id TEXT NOT NULL,
                    receipt_json BLOB NOT NULL
                );
                CREATE TABLE IF NOT EXISTS distro_shutdown_attempts (
                    shutdown_id TEXT NOT NULL,
                    distro_instance_id TEXT NOT NULL,
                    attempt_number INTEGER NOT NULL CHECK(attempt_number >= 1),
                    receipt_json BLOB NOT NULL,
                    PRIMARY KEY(shutdown_id,distro_instance_id,attempt_number)
                );
                """
            )
            connection.execute(
                "INSERT OR IGNORE INTO distro_containment_metadata VALUES (?,?,0)",
                (self.distro_instance_id, DISTRO_CONTAINMENT_SCHEMA_VERSION),
            )
        finally:
            connection.close()

    @staticmethod
    def _record(row: sqlite3.Row) -> ContainedProcessRecord:
        return ContainedProcessRecord(
            DISTRO_CONTAINMENT_SCHEMA_VERSION,
            row["distro_instance_id"],
            row["component_id"],
            row["operation_id"],
            int(row["pid"]),
            row["process_start_token"],
            int(row["process_group_id"]),
            row["status"],
            int(row["registered_at_ns"]),
            None if row["terminal_at_ns"] is None else int(row["terminal_at_ns"]),
            row["terminal_reason"],
        )

    def register(
        self,
        *,
        component_id: str,
        operation_id: str,
        pid: int,
        process_group_id: int,
        observed_at_ns: int,
        identity_observation: ProcessIdentityObservation | None = None,
        process_owner: subprocess.Popen[bytes] | None = None,
    ) -> ContainedProcessRecord:
        # Keep the original wait owner so force cleanup can reap that child,
        # rather than treating its zombie as an indefinitely surviving group.
        # Serialize publication with this registry's stop/signal operations.
        with self._owned_process_lock:
            if process_owner is not None:
                if not isinstance(process_owner, _POPEN_TYPE) or process_owner.pid != pid:
                    raise DistroContainmentError("process owner differs from registered PID")
                if process_owner.returncode is not None:
                    raise DistroContainmentError("process owner has already reaped its child")
                if len(self._owned_processes) + len(self._launch_slots) >= MAX_CONTAINED_PROCESSES:
                    raise DistroContainmentError("owned process handle limit reached")
            record = self._register(
                component_id=component_id, operation_id=operation_id, pid=pid,
                process_group_id=process_group_id, observed_at_ns=observed_at_ns,
                identity_observation=identity_observation,
            )
            if process_owner is not None:
                self._owned_processes[(record.pid, record.process_start_token)] = process_owner
            return record

    def _register(
        self,
        *,
        component_id: str,
        operation_id: str,
        pid: int,
        process_group_id: int,
        observed_at_ns: int,
        identity_observation: ProcessIdentityObservation | None = None,
    ) -> ContainedProcessRecord:
        component_id = _identifier(component_id, "component_id")
        operation_id = _identifier(operation_id, "operation_id")
        _positive(pid, "pid")
        _positive(process_group_id, "process_group_id")
        _positive(observed_at_ns, "observed_at_ns")
        if identity_observation is None:
            observation = observe_process_identity(pid, observed_at_ns=observed_at_ns)
        else:
            if not isinstance(identity_observation, ProcessIdentityObservation):
                raise TypeError(
                    "identity_observation must be a ProcessIdentityObservation or null"
                )
            if (
                identity_observation.pid != pid
                or identity_observation.observed_at_ns != observed_at_ns
            ):
                raise DistroContainmentError(
                    "supplied process observation differs from registration identity"
                )
            observation = identity_observation
        if observation.state != "running" or observation.process_start_token is None:
            raise DistroContainmentError(
                "only an exact observable running process can be contained"
            )
        if os.name == "posix":
            self._verify_posix_process_group(pid, process_group_id)
        record = ContainedProcessRecord(
            DISTRO_CONTAINMENT_SCHEMA_VERSION,
            self.distro_instance_id,
            component_id,
            operation_id,
            pid,
            observation.process_start_token,
            process_group_id,
            "active",
            observed_at_ns,
            None,
            None,
        )
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            metadata = connection.execute(
                "SELECT shutting_down FROM distro_containment_metadata "
                "WHERE distro_instance_id=?",
                (self.distro_instance_id,),
            ).fetchone()
            if metadata is None or int(metadata["shutting_down"]):
                raise DistroContainmentError(
                    "distro containment is shutting down; registration rejected"
                )
            active_count = int(
                connection.execute(
                    "SELECT count(*) FROM distro_contained_processes "
                    "WHERE distro_instance_id=? AND status='active'",
                    (self.distro_instance_id,),
                ).fetchone()[0]
            )
            if active_count >= MAX_CONTAINED_PROCESSES:
                raise DistroContainmentError("contained process limit reached")
            existing = connection.execute(
                "SELECT * FROM distro_contained_processes WHERE "
                "distro_instance_id=? AND pid=? AND process_start_token=?",
                (self.distro_instance_id, pid, record.process_start_token),
            ).fetchone()
            if existing is not None:
                observed = self._record(existing)
                if observed != record:
                    raise DistroContainmentError(
                        "process identity is already registered differently"
                    )
                if self.backend is not None:
                    self.backend.attach(pid)
                connection.commit()
                self._emit(
                    level="INFO",
                    event_type="distro.process.register.replayed",
                    message="Replayed exact contained-process registration.",
                    correlation={"operation_id": operation_id},
                    details=observed.as_dict(),
                    outcome="replayed",
                )
                return observed
            connection.execute(
                "INSERT INTO distro_contained_processes VALUES (?,?,?,?,?,?,?,?,?,?)",
                (
                    record.distro_instance_id,
                    record.pid,
                    record.process_start_token,
                    record.component_id,
                    record.operation_id,
                    record.process_group_id,
                    record.status,
                    record.registered_at_ns,
                    None,
                    None,
                ),
            )
            if self.backend is not None:
                self.backend.attach(pid)
            connection.commit()
            self._emit(
                level="INFO",
                event_type="distro.process.registered",
                message="Registered and contained an exact process incarnation.",
                correlation={"operation_id": operation_id},
                details=record.as_dict(),
                outcome="accepted",
                durable=True,
            )
            return record
        except BaseException:
            connection.rollback()
            raise
        finally:
            connection.close()

    def active(
        self, *, component_id: str | None = None
    ) -> tuple[ContainedProcessRecord, ...]:
        if component_id is not None:
            component_id = _identifier(component_id, "component_id")
        connection = self._connect()
        try:
            if component_id is None:
                rows = connection.execute(
                    "SELECT * FROM distro_contained_processes WHERE "
                    "distro_instance_id=? AND status='active' ORDER BY pid",
                    (self.distro_instance_id,),
                ).fetchall()
            else:
                rows = connection.execute(
                    "SELECT * FROM distro_contained_processes WHERE "
                    "distro_instance_id=? AND component_id=? AND "
                    "status='active' ORDER BY pid",
                    (self.distro_instance_id, component_id),
                ).fetchall()
            if len(rows) > MAX_CONTAINED_PROCESSES:
                raise DistroContainmentError("active process result exceeds limit")
            return tuple(self._record(row) for row in rows)
        finally:
            connection.close()

    def stop_exact(
        self,
        record: ContainedProcessRecord,
        *,
        observed_at_ns: int,
        graceful_timeout_seconds: float = 5.0,
        force_timeout_seconds: float = 2.0,
    ) -> tuple[ContainedProcessRecord | None, ContainedProcessRecord | None]:
        """Stop one registered incarnation without closing distro admission."""

        if not isinstance(record, ContainedProcessRecord):
            raise TypeError("record must be a ContainedProcessRecord")
        if record.distro_instance_id != self.distro_instance_id:
            raise DistroContainmentError("process belongs to another distro instance")
        _positive(observed_at_ns, "observed_at_ns")
        if not all(
            math.isfinite(value) and value >= 0
            for value in (graceful_timeout_seconds, force_timeout_seconds)
        ):
            raise ValueError("shutdown timeouts must be finite and nonnegative")
        current = next(
            (
                item
                for item in self.active(component_id=record.component_id)
                if item.pid == record.pid
                and item.process_start_token == record.process_start_token
            ),
            None,
        )
        if current is None:
            self._release_terminal_owner(record)
            return record if record.status != "active" else None, None
        state = self._identity_state(current, observed_at_ns=observed_at_ns)
        if state in {"absent", "reused"}:
            # Unrelated process churn can make a session observation unknown.
            # Recheck within the existing stop budget; never signal an absent PID.
            deadline = time.monotonic() + force_timeout_seconds
            while not self._execution_absent(current, state):
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return None, current
                time.sleep(min(0.05, remaining))
                observed_at_ns = max(time.time_ns(), observed_at_ns)
                state = self._identity_state(current, observed_at_ns=observed_at_ns)
                if state not in {"absent", "reused"}:
                    return None, current
        if state == "absent":
            return (
                self.mark_terminal(
                    current,
                    status="exited",
                    reason="already_absent",
                    observed_at_ns=observed_at_ns,
                ),
                None,
            )
        if state == "reused":
            return (
                self.mark_terminal(
                    current,
                    status="identity_reused",
                    reason="pid_now_identifies_another_process",
                    observed_at_ns=observed_at_ns,
                ),
                None,
            )
        if state == "inaccessible":
            return None, current
        self._signal(current, signal.SIGTERM)
        deadline = time.monotonic() + graceful_timeout_seconds
        while time.monotonic() < deadline:
            state = self._identity_state(current, observed_at_ns=max(time.time_ns(), 1))
            if state not in {"same", "inaccessible"} or self._owned_child_exited(current):
                break
            time.sleep(0.05)
        force_sent = False
        if state == "same":
            force_sent = self._signal(current, signal.SIGKILL)
            if os.name == "nt":
                subprocess.run(
                    ["taskkill.exe", "/PID", str(current.pid), "/T", "/F"],
                    check=False,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=5,
                )
            deadline = time.monotonic() + force_timeout_seconds
            while time.monotonic() < deadline:
                state = self._post_force_identity(
                    current,
                    force_sent=force_sent,
                    observed_at_ns=max(time.time_ns(), 1),
                )
                if self._execution_absent(current, state):
                    break
                time.sleep(0.05)
        # Also poll and reobserve when the force timeout is zero.
        state = self._post_force_identity(
            current,
            force_sent=force_sent,
            observed_at_ns=max(time.time_ns(), 1),
        )
        if not self._execution_absent(current, state):
            return None, current
        status = "identity_reused" if state == "reused" else "stopped"
        reason = (
            "pid_now_identifies_another_process"
            if state == "reused"
            else "exact_process_stop"
        )
        return (
            self.mark_terminal(
                current,
                status=status,
                reason=reason,
                observed_at_ns=max(time.time_ns(), observed_at_ns),
            ),
            None,
        )

    def mark_terminal(
        self,
        record: ContainedProcessRecord,
        *,
        status: str,
        reason: str,
        observed_at_ns: int,
    ) -> ContainedProcessRecord:
        if status not in CONTAINED_PROCESS_STATUSES or status == "active":
            raise ValueError("terminal status is invalid")
        _positive(observed_at_ns, "observed_at_ns")
        if not isinstance(reason, str) or not reason or len(reason) > 512:
            raise ValueError("reason must be bounded nonempty text")
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            connection.execute(
                "UPDATE distro_contained_processes SET status=?,terminal_at_ns=?,"
                "terminal_reason=? WHERE distro_instance_id=? AND pid=? AND "
                "process_start_token=? AND status='active'",
                (
                    status,
                    observed_at_ns,
                    reason,
                    record.distro_instance_id,
                    record.pid,
                    record.process_start_token,
                ),
            )
            row = connection.execute(
                "SELECT * FROM distro_contained_processes WHERE distro_instance_id=? "
                "AND pid=? AND process_start_token=?",
                (record.distro_instance_id, record.pid, record.process_start_token),
            ).fetchone()
            connection.commit()
            if row is None:
                raise DistroContainmentError("contained process record disappeared")
            terminal = self._record(row)
            self._release_terminal_owner(terminal)
            self._emit(
                level="INFO",
                event_type="distro.process.terminal",
                message="Recorded the terminal state of an exact contained process.",
                correlation={"operation_id": terminal.operation_id},
                details=terminal.as_dict(),
                outcome=status,
                durable=True,
            )
            return terminal
        except BaseException:
            connection.rollback()
            raise
        finally:
            connection.close()

    def _release_terminal_owner(self, record: ContainedProcessRecord) -> None:
        key = (record.pid, record.process_start_token)
        with self._owned_process_lock:
            process = self._owned_processes.get(key)
            if process is None:
                return
            # Do not reap a still-observable leader through terminal cleanup:
            # its identity may still be needed for group force escalation.
            state = self._identity_state(record, observed_at_ns=max(time.time_ns(), 1))
            if state not in {"absent", "reused"}:
                return
            if process.poll() is not None:
                del self._owned_processes[key]

    def _post_force_identity(
        self,
        record: ContainedProcessRecord,
        *,
        force_sent: bool,
        observed_at_ns: int,
    ) -> str:
        with self._owned_process_lock:
            state = self._identity_state(record, observed_at_ns=observed_at_ns)
            if force_sent and state == "same":
                process = self._owned_processes.get(
                    (record.pid, record.process_start_token)
                )
                if process is not None:
                    # Only the existing Popen owner reaps, and only after
                    # force escalation. Graceful checks preserve the leader
                    # identity until the group has received SIGKILL.
                    process.poll()
                    state = self._identity_state(
                        record, observed_at_ns=max(time.time_ns(), observed_at_ns)
                    )
                if state == "same":
                    # An adopted process has no Popen owner here. After the
                    # exact group force signal, a zombie is completed execution,
                    # even if another parent has not reaped its status yet.
                    observation = observe_process_identity(
                        record.pid, observed_at_ns=max(time.time_ns(), observed_at_ns),
                        require_live=True,
                    )
                    if observation.state == "absent":
                        state = "absent"
            return state

    def _owned_child_exited(self, record: ContainedProcessRecord) -> bool:
        with self._owned_process_lock:
            process = self._owned_processes.get((record.pid, record.process_start_token))
            if os.name != "posix" or process is None:
                return False
            try:
                return observe_unreaped_child_exit(process) is not None
            except (OSError, RuntimeError):
                return False

    @staticmethod
    def _verify_posix_process_group(pid: int, process_group_id: int) -> None:
        """SEC-06: Verify process_group_id matches os.getpgid(pid) and never equals os.getpgrp()."""
        try:
            actual_pgid = os.getpgid(pid)
            own_pgid = os.getpgrp()
        except OSError as exc:
            raise DistroContainmentError(
                "cannot verify process_group_id for contained process"
            ) from exc
        if process_group_id != actual_pgid:
            raise DistroContainmentError(
                "process_group_id differs from the running process's actual process group"
            )
        if process_group_id == own_pgid or process_group_id == 1:
            raise DistroContainmentError(
                "contained process must run in its own process group, never Agent Rocko's"
            )

    def _signal(self, record: ContainedProcessRecord, sig: signal.Signals) -> bool:
        # Serialize this instance's final identity check and signal against
        # its own polling. Other instances and external wait owners remain
        # outside this lock; this is not a process-group ownership guarantee.
        with self._owned_process_lock:
            if self._identity_state(
                record, observed_at_ns=max(time.time_ns(), 1)
            ) != "same":
                return False
            if os.name == "posix":
                process = self._owned_processes.get((record.pid, record.process_start_token))
                if process is not None:
                    try:
                        signal_owned_child_group(process, record.process_start_token, sig)
                        return True
                    except (OSError, RuntimeError):
                        return False
                try:
                    actual_pgid = os.getpgid(record.pid)
                    own_pgid = os.getpgrp()
                    if (
                        actual_pgid == record.process_group_id
                        and record.process_group_id != own_pgid
                        and record.process_group_id != 1
                    ):
                        os.killpg(record.process_group_id, sig)
                        return True
                except (ProcessLookupError, PermissionError, OSError):
                    pass
            try:
                os.kill(record.pid, sig)
            except (ProcessLookupError, PermissionError, OSError):
                return False
            # Preserve the PID fallback, but on POSIX it does not authorize
            # reaping the leader before a successful group force signal.
            return os.name != "posix"

    def stop_all(
        self,
        *,
        observed_at_ns: int,
        graceful_timeout_seconds: float = 5.0,
        force_timeout_seconds: float = 2.0,
    ) -> tuple[
        tuple[ContainedProcessRecord, ...],
        tuple[ContainedProcessRecord, ...],
        tuple[int, ...],
    ]:
        _positive(observed_at_ns, "observed_at_ns")
        if not all(
            math.isfinite(value) and value >= 0
            for value in (graceful_timeout_seconds, force_timeout_seconds)
        ):
            raise ValueError("shutdown timeouts must be finite and nonnegative")
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            connection.execute(
                "UPDATE distro_containment_metadata SET shutting_down=1 "
                "WHERE distro_instance_id=?",
                (self.distro_instance_id,),
            )
            connection.commit()
        finally:
            connection.close()
        records = self.active()
        self._emit(
            level="INFO",
            event_type="distro.process.shutdown.started",
            message="Started exact whole-distro child-process shutdown.",
            details={"registered_process_count": len(records)},
            outcome="started",
            durable=True,
        )
        pending: list[ContainedProcessRecord] = []
        inaccessible: list[ContainedProcessRecord] = []
        results: list[ContainedProcessRecord] = []
        for record in records:
            observation = observe_process_identity(
                record.pid, observed_at_ns=observed_at_ns
            )
            if observation.state == "absent":
                if not self._execution_absent(record, "absent"):
                    inaccessible.append(record)
                    continue
                results.append(
                    self.mark_terminal(
                        record,
                        status="exited",
                        reason="already_absent",
                        observed_at_ns=observed_at_ns,
                    )
                )
            elif observation.state != "running":
                inaccessible.append(record)
            elif observation.process_start_token != record.process_start_token:
                if not self._execution_absent(record, "reused"):
                    inaccessible.append(record)
                    continue
                results.append(
                    self.mark_terminal(
                        record,
                        status="identity_reused",
                        reason="pid_now_identifies_another_process",
                        observed_at_ns=observed_at_ns,
                    )
                )
            else:
                self._signal(record, signal.SIGTERM)
                pending.append(record)
        deadline = time.monotonic() + graceful_timeout_seconds
        while pending and time.monotonic() < deadline:
            pending = [
                record
                for record in pending
                if self._identity_state(record, observed_at_ns=max(time.time_ns(), 1))
                in {"same", "inaccessible"}
            ]
            if pending and all(self._owned_child_exited(record) for record in pending):
                break
            if pending:
                time.sleep(0.05)
        if self.backend is not None:
            self.backend.force_stop()
        forced_keys: set[tuple[int, str]] = set()
        for record in pending:
            if (
                self._identity_state(record, observed_at_ns=max(time.time_ns(), 1))
                != "same"
            ):
                continue
            if self._signal(record, signal.SIGKILL):
                forced_keys.add((record.pid, record.process_start_token))
            if os.name == "nt":
                subprocess.run(
                    ["taskkill.exe", "/PID", str(record.pid), "/T", "/F"],
                    check=False,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=5,
                )
        deadline = time.monotonic() + force_timeout_seconds
        while pending and time.monotonic() < deadline:
            pending = [
                record
                for record in pending
                if not self._execution_absent(record, self._post_force_identity(
                    record,
                    force_sent=(record.pid, record.process_start_token) in forced_keys,
                    observed_at_ns=max(time.time_ns(), 1),
                ))
            ]
            if pending:
                time.sleep(0.05)
        final_states = {
            (record.pid, record.process_start_token): self._post_force_identity(
                record,
                force_sent=(record.pid, record.process_start_token) in forced_keys,
                observed_at_ns=max(time.time_ns(), 1),
            )
            for record in records
        }
        survivors = tuple(
            sorted(
                (
                    record
                    for record in records
                    if not self._execution_absent(
                        record, final_states[(record.pid, record.process_start_token)]
                    )
                ),
                key=lambda item: item.pid,
            )
        )
        survivor_keys = {(item.pid, item.process_start_token) for item in survivors}
        for record in records:
            if (record.pid, record.process_start_token) in survivor_keys:
                continue
            if any(
                item.pid == record.pid
                and item.process_start_token == record.process_start_token
                for item in results
            ):
                continue
            state = final_states[(record.pid, record.process_start_token)]
            if state == "reused":
                status = "identity_reused"
                reason = "pid_now_identifies_another_process"
            elif state == "absent":
                status = "stopped"
                reason = "distro_shutdown"
            else:
                continue
            results.append(
                self.mark_terminal(
                    record,
                    status=status,
                    reason=reason,
                    observed_at_ns=max(time.time_ns(), observed_at_ns),
                )
            )
        cgroup_survivors = () if self.backend is None else self.backend.process_ids()
        outcome = "clean" if not survivors and not cgroup_survivors else "incomplete"
        self._emit(
            level="INFO" if outcome == "clean" else "ERROR",
            event_type="distro.process.shutdown.completed",
            message="Completed exact whole-distro child-process shutdown.",
            details={
                "terminal_process_count": len(results),
                "registered_survivor_count": len(survivors),
                "cgroup_survivor_pids": list(cgroup_survivors),
            },
            outcome=outcome,
            durable=True,
        )
        return (
            tuple(sorted(results, key=lambda item: item.pid)),
            survivors,
            cgroup_survivors,
        )

    @staticmethod
    def _execution_absent(record: ContainedProcessRecord, state: str) -> bool:
        if state not in {"absent", "reused"}:
            return False
        if os.name != "posix":
            return True
        # Linux cannot reuse the group leader's PID while that old group exists.
        if state == "reused" and record.process_group_id == record.pid:
            return True
        return process_group_execution_absent(record.process_group_id)

    @staticmethod
    def _identity_state(record: ContainedProcessRecord, *, observed_at_ns: int) -> str:
        observation = observe_process_identity(
            record.pid, observed_at_ns=observed_at_ns
        )
        if observation.state == "running":
            return (
                "same"
                if observation.process_start_token == record.process_start_token
                else "reused"
            )
        if observation.state == "absent":
            return "absent"
        return "inaccessible"

    def launch(
        self,
        argv: Sequence[str],
        *,
        component_id: str,
        operation_id: str,
        cwd: str | Path,
        environment: Mapping[str, str] | None = None,
        observed_at_ns: int,
    ) -> tuple[subprocess.Popen[bytes], ContainedProcessRecord]:
        argv = _bounded_argv(argv)
        directory = Path(cwd).resolve(strict=True)
        if not directory.is_dir() or directory.is_symlink():
            raise ValueError("cwd must be a real directory")
        environment = {} if environment is None else environment
        if not isinstance(environment, Mapping) or any(
            not isinstance(key, str)
            or not key
            or not isinstance(value, str)
            or "\0" in key
            or "\0" in value
            for key, value in environment.items()
        ):
            raise TypeError("environment must be a string mapping")
        child_environment = {
            "PATH": os.environ.get("PATH", ""),
            "PYTHONNOUSERSITE": "1",
            "PYTHONDONTWRITEBYTECODE": "1",
            "AR_DISTRO_INSTANCE_ID": self.distro_instance_id,
            **dict(environment),
        }
        self._emit(
            level="INFO",
            event_type="distro.process.launch.requested",
            message="Launching a process through the distro containment authority.",
            correlation={"operation_id": operation_id},
            details={
                "component_id": component_id,
                "argv": list(argv),
                "cwd": str(directory),
            },
            outcome="started",
        )
        creationflags = 0
        if os.name == "nt":
            creationflags = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        slot = object()
        process: subprocess.Popen[bytes] | None = None
        with self._owned_process_lock:
            if len(self._owned_processes) + len(self._launch_slots) >= MAX_CONTAINED_PROCESSES:
                raise DistroContainmentError("owned process handle limit reached")
            self._launch_slots[slot] = None
        try:
            # Publish the association under the same lock used by stop polling
            # and signaling, so registration cannot expose an unowned child
            # to those operations within this instance.
            with self._owned_process_lock:
                process = subprocess.Popen(
                    argv,
                    cwd=directory,
                    env=child_environment,
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    shell=False,
                    start_new_session=os.name == "posix",
                    creationflags=creationflags,
                )
                self._launch_slots[slot] = process
                group_id = os.getpgid(process.pid) if os.name == "posix" else process.pid
                record = self.register(
                    component_id=component_id,
                    operation_id=operation_id,
                    pid=process.pid,
                    process_group_id=group_id,
                    observed_at_ns=observed_at_ns,
                )
                key = (record.pid, record.process_start_token)
                if key in self._owned_processes:
                    raise DistroContainmentError("owned process identity already associated")
                self._owned_processes[key] = process
                del self._launch_slots[slot]
            return process, record
        except BaseException as error:
            if process is None:
                with self._owned_process_lock:
                    self._launch_slots.pop(slot, None)
                raise
            # Keep the reserved slot and its handle if cleanup cannot confirm
            # exit. Never hold the association lock across a blocking wait.
            try:
                process.kill()
                process.wait(timeout=5)
            finally:
                if process.returncode is not None:
                    with self._owned_process_lock:
                        self._launch_slots.pop(slot, None)
            self._emit(
                level="ERROR",
                event_type="distro.process.launch.failed",
                message="Contained process launch failed and the child was terminated.",
                correlation={"operation_id": operation_id},
                details={"component_id": component_id, "error": error},
                outcome="failed",
                durable=True,
            )
            raise


# Explicit shutdown phases (Wave 5). Alphabetical order stopped
# "activity-orchestration-workflows" and then the model routes and transports
# while in-flight parent deliveries still used them. Workflows now drain while
# routes stay live; ties within a phase keep deterministic alphabetical order.
SHUTDOWN_PHASE_INGRESS = 10  # ingress, schedulers, background scanners and setup jobs
SHUTDOWN_PHASE_WORKFLOWS = 20  # workflow runtimes and their completion delivery
SHUTDOWN_PHASE_ACTIVITIES = 30  # other activity runtimes; the default for unlisted IDs
SHUTDOWN_PHASE_MODEL_HARNESS = 40  # active model exchanges
SHUTDOWN_PHASE_MODEL_ROUTES = 50  # model routes, endpoint transports and pools
SHUTDOWN_PHASE_FINALIZERS = 60  # private workers, resource finalizer, storage flush
_SHUTDOWN_PHASES = {
    **dict.fromkeys((
        "account-tool-startup", "activity-creative-resource-monitor",
        "activity-schedule-dispatch-clock", "component-setup-jobs", "model-hub-downloads",
        "native-cli-updates", "on-demand-model-setups", "project-copy-retirement",
        "python-environment-follow", "runtime-update-jobs", "self-index",
        "server-network-access",
    ), SHUTDOWN_PHASE_INGRESS),
    "activity-orchestration-workflows": SHUTDOWN_PHASE_WORKFLOWS,
    "model-harness": SHUTDOWN_PHASE_MODEL_HARNESS,
    **dict.fromkeys((
        "gateway-cli-routes", "inference-model-fleet", "lm-studio-loopback-bridge",
        "lm-studio-models", "model-provider-endpoint-transports", "native-cli-auth",
    ), SHUTDOWN_PHASE_MODEL_ROUTES),
    **dict.fromkeys((
        "private-workers", "resources-finalizer", "storage-cleanup", "storage-keeper",
        "windows-resource-counter",
    ), SHUTDOWN_PHASE_FINALIZERS),
}


def shutdown_phase(participant: Any) -> int:
    """A participant's phase: its own integer ``shutdown_phase``, else the table."""
    explicit = getattr(participant, "shutdown_phase", None)
    if type(explicit) is int:
        return explicit
    return _SHUTDOWN_PHASES.get(participant.participant_id, SHUTDOWN_PHASE_ACTIVITIES)


class DistroShutdownCoordinator:
    """Stop logical runtimes in phases, then prove no registered process survives."""

    def __init__(
        self,
        containment: DistroProcessContainment,
        participants: Sequence[DistroShutdownParticipant],
    ) -> None:
        if not isinstance(containment, DistroProcessContainment):
            raise TypeError("containment must be a DistroProcessContainment")
        self.containment = containment
        if len(participants) > MAX_SHUTDOWN_PARTICIPANTS:
            raise ValueError("shutdown participant count exceeds its bound")
        normalized = tuple(sorted(
            participants, key=lambda item: (shutdown_phase(item), item.participant_id)
        ))
        if len({item.participant_id for item in normalized}) != len(normalized):
            raise ValueError("shutdown participant IDs must be unique")
        for participant in normalized:
            _identifier(participant.participant_id, "participant_id")
            if not callable(participant.stop):
                raise TypeError("shutdown participant must provide stop")
        self.participants = normalized

    def shutdown(
        self,
        shutdown_id: str,
        *,
        started_at_ns: int,
    ) -> DistroShutdownReceipt:
        shutdown_id = _identifier(shutdown_id, "shutdown_id")
        _positive(started_at_ns, "started_at_ns")
        existing_receipt = self.load_shutdown_receipt(shutdown_id)
        if existing_receipt is not None:
            if (existing_receipt.clean
                    and self.containment._completed_shutdown_receipt == existing_receipt
                    and {row["participant_id"] for row in existing_receipt.participant_results}
                        == {item.participant_id for item in self.participants}):
                return existing_receipt
            started_at_ns = max(
                started_at_ns,
                existing_receipt.completed_at_ns + 1,
            )
        self.containment._emit(
            level="INFO",
            event_type="distro.shutdown.started",
            message="Started coordinated whole-distro shutdown.",
            correlation={"shutdown_id": shutdown_id},
            details={
                "participant_count": len(self.participants),
                "retrying_incomplete_receipt": existing_receipt is not None,
            },
            outcome="started",
            durable=True,
        )
        participant_results = []
        participant_failed = False
        for participant in self.participants:
            began = time.monotonic()
            try:
                result = participant.stop()
                if not isinstance(result, Mapping):
                    raise TypeError("participant result must be an object")
                normalized_result = _bounded_participant_result(result)
                participant_results.append(
                    {
                        "participant_id": participant.participant_id,
                        "ok": True,
                        "result": normalized_result,
                        "error_type": None,
                    }
                )
            except Exception as error:
                participant_failed = True
                participant_results.append(
                    {
                        "participant_id": participant.participant_id,
                        "ok": False,
                        "result": None,
                        "error_type": type(error).__name__,
                    }
                )
                # Source158: a participant's own words can carry secrets, so only a reason it marked log-safe
                # (host-written, such as thread names and code places) reaches the log.
                safe = getattr(error, "log_safe_reason", None)
                self.containment._emit(
                    level="ERROR",
                    event_type="distro.shutdown.participant_failed",
                    message="A shutdown participant did not stop cleanly.",
                    correlation={"shutdown_id": shutdown_id},
                    details={"participant_id": participant.participant_id, "error_type": type(error).__name__,
                             **({"reason": safe[:800]} if isinstance(safe, str) else {})},
                    outcome="failed",
                    durable=True,
                )
            elapsed = time.monotonic() - began
            if elapsed >= SLOW_SHUTDOWN_PARTICIPANT_SECONDS:
                self.containment._emit(
                    level="INFO",
                    event_type="distro.shutdown.participant_slow",
                    message="A shutdown participant took a long time.",
                    correlation={"shutdown_id": shutdown_id},
                    details={"participant_id": participant.participant_id, "elapsed_ms": round(elapsed * 1000)},
                    outcome="slow",
                    durable=False,
                )
        process_results, survivors, cgroup_survivors = self.containment.stop_all(
            observed_at_ns=max(time.time_ns(), started_at_ns)
        )
        completed_at_ns = max(time.time_ns(), started_at_ns)
        receipt = DistroShutdownReceipt(
            DISTRO_CONTAINMENT_SCHEMA_VERSION,
            shutdown_id,
            self.containment.distro_instance_id,
            tuple(participant_results),
            process_results,
            survivors,
            cgroup_survivors,
            started_at_ns,
            completed_at_ns,
            not participant_failed and not survivors and not cgroup_survivors,
        )
        encoded_receipt = json.dumps(
            receipt.as_dict(),
            ensure_ascii=False,
            allow_nan=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
        if len(encoded_receipt) > MAX_DISTRO_SHUTDOWN_RECEIPT_BYTES:
            raise DistroContainmentError(
                "distro shutdown receipt exceeds its byte limit"
            )
        connection = self.containment._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            if existing_receipt is not None:
                previous_encoded = json.dumps(
                    existing_receipt.as_dict(),
                    ensure_ascii=False,
                    allow_nan=False,
                    sort_keys=True,
                    separators=(",", ":"),
                ).encode("utf-8")
                connection.execute(
                    "INSERT OR IGNORE INTO distro_shutdown_attempts VALUES (?,?,?,?)",
                    (
                        shutdown_id,
                        self.containment.distro_instance_id,
                        1,
                        previous_encoded,
                    ),
                )
            prior_attempt = connection.execute(
                "SELECT COALESCE(MAX(attempt_number),0) AS attempt_number "
                "FROM distro_shutdown_attempts WHERE shutdown_id=? "
                "AND distro_instance_id=?",
                (shutdown_id, self.containment.distro_instance_id),
            ).fetchone()
            attempt_number = int(prior_attempt["attempt_number"]) + 1
            connection.execute(
                "INSERT INTO distro_shutdown_attempts VALUES (?,?,?,?)",
                (
                    shutdown_id,
                    self.containment.distro_instance_id,
                    attempt_number,
                    encoded_receipt,
                ),
            )
            connection.execute(
                "INSERT INTO distro_shutdown_receipts VALUES (?,?,?) "
                "ON CONFLICT(shutdown_id) DO UPDATE SET "
                "distro_instance_id=excluded.distro_instance_id, "
                "receipt_json=excluded.receipt_json",
                (
                    shutdown_id,
                    self.containment.distro_instance_id,
                    encoded_receipt,
                ),
            )
            connection.commit()
        except BaseException:
            connection.rollback()
            raise
        finally:
            connection.close()
        self.containment._emit(
            level="INFO" if receipt.clean else "ERROR",
            event_type="distro.shutdown.completed",
            message="Completed coordinated whole-distro shutdown.",
            correlation={"shutdown_id": shutdown_id},
            details={
                **receipt.as_dict(),
                "retried_incomplete_receipt": existing_receipt is not None,
            },
            outcome="clean" if receipt.clean else "incomplete",
            durable=True,
        )
        if not receipt.clean:
            raise DistroShutdownIncomplete(
                "distro shutdown completed with participant failures or survivors"
            )
        self.containment._completed_shutdown_receipt = receipt
        return receipt

    def load_shutdown_receipt(self, shutdown_id: str) -> DistroShutdownReceipt | None:
        shutdown_id = _identifier(shutdown_id, "shutdown_id")
        connection = self.containment._connect()
        try:
            existing = connection.execute(
                "SELECT receipt_json FROM distro_shutdown_receipts WHERE shutdown_id=? "
                "AND distro_instance_id=?",
                (shutdown_id, self.containment.distro_instance_id),
            ).fetchone()
        finally:
            connection.close()
        if existing is None:
            return None
        encoded_receipt = bytes(existing["receipt_json"])
        if len(encoded_receipt) > MAX_DISTRO_SHUTDOWN_RECEIPT_BYTES:
            raise DistroContainmentError(
                "stored distro shutdown receipt exceeds its byte limit"
            )
        try:
            value = json.loads(encoded_receipt)
        except (UnicodeDecodeError, json.JSONDecodeError) as error:
            raise DistroContainmentError(
                "stored distro shutdown receipt is malformed"
            ) from error
        if not isinstance(value, Mapping):
            raise DistroContainmentError("shutdown receipt must be an object")
        return DistroShutdownReceipt(
            value["schema_version"],
            value["shutdown_id"],
            value["distro_instance_id"],
            tuple(value["participant_results"]),
            tuple(ContainedProcessRecord(**item) for item in value["process_results"]),
            tuple(ContainedProcessRecord(**item) for item in value["survivors"]),
            tuple(value.get("cgroup_survivor_pids", ())),
            value["started_at_ns"],
            value["completed_at_ns"],
            value["clean"],
        )


__all__ = [
    "CONTAINED_PROCESS_STATUSES",
    "DISTRO_CONTAINMENT_SCHEMA_VERSION",
    "MAX_CONTAINED_ARGUMENT_BYTES",
    "MAX_CONTAINED_ARGUMENTS",
    "MAX_CGROUP_PROCS_BYTES",
    "MAX_CONTAINED_PROCESSES",
    "MAX_DISTRO_SHUTDOWN_RECEIPT_BYTES",
    "MAX_SHUTDOWN_PARTICIPANTS",
    "MAX_SHUTDOWN_PARTICIPANT_RESULT_BYTES",
    "ContainedProcessRecord",
    "DistroContainmentError",
    "DistroProcessContainment",
    "DistroShutdownCoordinator",
    "DistroShutdownIncomplete",
    "DistroShutdownParticipant",
    "DistroShutdownReceipt",
    "LinuxCgroupV2Containment",
    "ModelHarnessShutdownParticipant",
    "ProcessContainmentBackend",
]
