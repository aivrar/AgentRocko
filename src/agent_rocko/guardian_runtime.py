"""Exact contained runtime restart controller for independent self-build guardians."""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import tempfile
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .bounded_json import loads_bounded_json, read_bounded_bytes
from .distro_containment import ContainedProcessRecord, DistroProcessContainment
from .operation_debug_log import OperationDebugLog
from .process_identity import observe_process_identity
from .self_build_guardian import SelfBuildCheckResult
from .self_build_workspace import SELF_BUILD_SCHEMA_VERSION


MAX_GUARDIAN_RUNTIME_STATE_BYTES = 256 * 1024
MAX_GUARDIAN_RUNTIME_SETTLE_SECONDS = 30.0
_ID = re.compile(r"\A[A-Za-z0-9][A-Za-z0-9._:/-]{0,255}\Z")


class GuardianRuntimeError(RuntimeError):
    """Raised when the guardian cannot prove exact runtime ownership."""


def _identifier(value: Any, field: str) -> str:
    if not isinstance(value, str) or _ID.fullmatch(value) is None:
        raise ValueError(f"{field} must be a bounded opaque identifier")
    return value


def _canonical_json(value: Mapping[str, Any]) -> bytes:
    payload = json.dumps(
        dict(value),
        ensure_ascii=False,
        allow_nan=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    if len(payload) > MAX_GUARDIAN_RUNTIME_STATE_BYTES:
        raise GuardianRuntimeError("guardian runtime state exceeds its byte limit")
    return payload


def _atomic_write(path: Path, value: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    if path.parent.is_symlink() or path.is_symlink():
        raise GuardianRuntimeError("guardian runtime state path cannot be a symlink")
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{path.name}.", suffix=".tmp", dir=path.parent
    )
    temporary = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(_canonical_json(value))
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


class ContainedGuardianRuntimeController:
    """Stop/start one exact AR runtime using the durable distro registry."""

    def __init__(
        self,
        state_root: str | Path,
        *,
        containment: DistroProcessContainment,
        argv: Sequence[str],
        component_id: str,
        operation_id: str,
        executor_id: str = "guardian-runtime-controller",
        environment: Mapping[str, str] | None = None,
        settle_seconds: float = 0.1,
        operation_log: OperationDebugLog | None = None,
    ) -> None:
        if not isinstance(containment, DistroProcessContainment):
            raise TypeError("containment must be a DistroProcessContainment")
        if isinstance(argv, (str, bytes, bytearray)) or not isinstance(argv, Sequence):
            raise TypeError("argv must be a sequence")
        self.argv = tuple(argv)
        if not self.argv or any(
            not isinstance(item, str) or not item or "\0" in item for item in self.argv
        ):
            raise ValueError("argv must contain bounded nonempty strings")
        if (
            isinstance(settle_seconds, bool)
            or not isinstance(settle_seconds, (int, float))
            or not 0 <= settle_seconds <= MAX_GUARDIAN_RUNTIME_SETTLE_SECONDS
        ):
            raise ValueError("settle_seconds is outside its bound")
        if environment is not None and not isinstance(environment, Mapping):
            raise TypeError("environment must be a mapping or null")
        if operation_log is not None and not isinstance(
            operation_log, OperationDebugLog
        ):
            raise TypeError("operation_log must be an OperationDebugLog or null")
        self.containment = containment
        self.component_id = _identifier(component_id, "component_id")
        self.operation_id = _identifier(operation_id, "operation_id")
        self.executor_id = _identifier(executor_id, "executor_id")
        self.environment = dict(environment or {})
        self.settle_seconds = float(settle_seconds)
        self.operation_log = operation_log
        self.root = (
            Path(os.path.abspath(os.fspath(state_root))) / "self-build" / "runtime"
        )
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        if self.root.is_symlink() or not self.root.is_dir():
            raise GuardianRuntimeError("guardian runtime root must be a real directory")
        self.state_path = self.root / "active-runtime.json"
        self._local_processes: dict[
            tuple[int, str], subprocess.Popen[bytes]
        ] = {}

    def _emit(
        self,
        *,
        level: str,
        event_type: str,
        message: str,
        promotion_id: str,
        details: Mapping[str, Any],
        outcome: str,
        durable: bool = True,
    ) -> None:
        if self.operation_log is None:
            return
        self.operation_log.emit(
            level=level,
            event_type=event_type,
            component="self_build.runtime_controller",
            message=message,
            correlation={
                "promotion_id": promotion_id,
                "operation_id": self.operation_id,
            },
            details=details,
            outcome=outcome,
            durable=durable,
        )

    def _result(
        self,
        action: str,
        status: str,
        details: Mapping[str, Any],
        observed_at_ns: int,
    ) -> SelfBuildCheckResult:
        evidence = hashlib.sha256(_canonical_json(details)).hexdigest()
        return SelfBuildCheckResult(
            SELF_BUILD_SCHEMA_VERSION,
            _identifier(f"runtime-{action}", "runtime check_id"),
            self.executor_id,
            status,
            evidence,
            observed_at_ns,
        )

    def _load(self) -> tuple[str, Path, tuple[ContainedProcessRecord, ...]] | None:
        if not self.state_path.exists():
            return None
        value = loads_bounded_json(
            read_bounded_bytes(
                self.state_path, max_bytes=MAX_GUARDIAN_RUNTIME_STATE_BYTES
            ),
            max_bytes=MAX_GUARDIAN_RUNTIME_STATE_BYTES,
        )
        if not isinstance(value, Mapping) or set(value) != {
            "schema_version",
            "build_id",
            "active_root",
            "processes",
        }:
            raise GuardianRuntimeError("guardian runtime state has an invalid shape")
        if value["schema_version"] != SELF_BUILD_SCHEMA_VERSION:
            raise GuardianRuntimeError("guardian runtime state schema is unsupported")
        build_id = _identifier(value["build_id"], "build_id")
        if not isinstance(value["active_root"], str) or not value["active_root"]:
            raise GuardianRuntimeError("guardian runtime active_root must be a string")
        active_root = Path(value["active_root"])
        if not active_root.is_absolute():
            raise GuardianRuntimeError("guardian runtime active_root must be absolute")
        if not isinstance(value["processes"], list):
            raise GuardianRuntimeError("guardian runtime processes must be an array")
        records = tuple(ContainedProcessRecord(**item) for item in value["processes"])
        if not records:
            raise GuardianRuntimeError("guardian runtime state cannot be empty")
        return build_id, active_root, records

    def _save(
        self,
        build_id: str,
        active_root: Path,
        records: Sequence[ContainedProcessRecord],
    ) -> None:
        build_id = _identifier(build_id, "build_id")
        normalized = tuple(records)
        if not normalized:
            raise GuardianRuntimeError("cannot persist an empty runtime")
        _atomic_write(
            self.state_path,
            {
                "schema_version": SELF_BUILD_SCHEMA_VERSION,
                "build_id": build_id,
                "active_root": str(active_root),
                "processes": [item.as_dict() for item in normalized],
            },
        )

    def _clear(self) -> None:
        self.state_path.unlink(missing_ok=True)

    def active_build_id(self) -> str | None:
        state = self._load()
        return None if state is None else state[0]

    def health(
        self,
        *,
        expected_build_id: str,
        expected_active_root: Path,
        observed_at_ns: int,
    ) -> tuple[str, dict[str, Any]]:
        expected_build_id = _identifier(expected_build_id, "expected_build_id")
        root = Path(expected_active_root).resolve(strict=True)
        state = self._load()
        if state is None:
            return "failed", {"reason": "runtime_state_missing"}
        build_id, active_root, records = state
        if active_root.resolve(strict=False) != root or build_id != expected_build_id:
            return "failed", {
                "reason": "runtime_build_or_root_mismatch",
                "expected_build_id": expected_build_id,
                "observed_build_id": build_id,
            }
        try:
            self._exact_active(records)
        except GuardianRuntimeError:
            return "failed", {"reason": "runtime_containment_identity_mismatch"}
        observations = [
            observe_process_identity(item.pid, observed_at_ns=observed_at_ns)
            for item in records
        ]
        exact = all(
            observed.state == "running"
            and observed.process_start_token == record.process_start_token
            for record, observed in zip(records, observations, strict=True)
        )
        return (
            "passed" if exact else "failed",
            {
                "build_id": build_id,
                "active_root": str(root),
                "processes": [item.as_dict() for item in records],
                "exact_processes_running": exact,
            },
        )

    def _exact_active(
        self, records: Sequence[ContainedProcessRecord]
    ) -> tuple[ContainedProcessRecord, ...]:
        active = self.containment.active(component_id=self.component_id)
        expected = {(item.pid, item.process_start_token) for item in records}
        actual = {(item.pid, item.process_start_token) for item in active}
        if actual != expected:
            raise GuardianRuntimeError(
                "runtime state differs from exact containment ownership"
            )
        return active

    def _stop(
        self,
        action: str,
        promotion_id: str,
        expected_build_id: str | None,
        observed_at_ns: int,
        *,
        absence_ok: bool = False,
    ) -> SelfBuildCheckResult:
        promotion_id = _identifier(promotion_id, "promotion_id")
        state = self._load()
        active = self.containment.active(component_id=self.component_id)
        if state is None:
            details = {"action": action, "build_id": None, "process_count": len(active)}
            status = (
                "passed"
                if not active and (expected_build_id is None or absence_ok)
                else "failed"
            )
            result = self._result(action, status, details, observed_at_ns)
            self._emit(
                level="INFO" if status == "passed" else "ERROR",
                event_type="self_build.runtime.stop",
                message="Checked and stopped the exact managed runtime.",
                promotion_id=promotion_id,
                details=details,
                outcome=status,
            )
            return result
        build_id, _, records = state
        if expected_build_id is not None and build_id != expected_build_id:
            details = {
                "action": action,
                "expected_build_id": expected_build_id,
                "observed_build_id": build_id,
            }
            return self._result(action, "failed", details, observed_at_ns)
        try:
            self._exact_active(records)
        except GuardianRuntimeError:
            details = {
                "action": action,
                "build_id": build_id,
                "reason": "containment_identity_mismatch",
            }
            return self._result(action, "failed", details, observed_at_ns)
        survivors = []
        terminal = []
        for index, record in enumerate(records):
            stopped, survivor = self.containment.stop_exact(
                record, observed_at_ns=observed_at_ns + index
            )
            process_key = (record.pid, record.process_start_token)
            local_process = self._local_processes.get(process_key)
            if local_process is not None:
                try:
                    local_process.wait(timeout=5)
                except subprocess.TimeoutExpired as exc:
                    raise GuardianRuntimeError(
                        "stopped runtime process could not be reaped"
                    ) from exc
                if survivor is not None:
                    stopped, survivor = self.containment.stop_exact(
                        record,
                        observed_at_ns=observed_at_ns + index,
                        graceful_timeout_seconds=0,
                        force_timeout_seconds=0,
                    )
                if survivor is None:
                    self._local_processes.pop(process_key, None)
            if stopped is not None:
                terminal.append(stopped)
            if survivor is not None:
                survivors.append(survivor)
        if not survivors:
            self._clear()
        details = {
            "action": action,
            "build_id": build_id,
            "terminal": [item.as_dict() for item in terminal],
            "survivors": [item.as_dict() for item in survivors],
        }
        status = "passed" if not survivors else "failed"
        self._emit(
            level="INFO" if status == "passed" else "ERROR",
            event_type="self_build.runtime.stop",
            message="Checked and stopped the exact managed runtime.",
            promotion_id=promotion_id,
            details=details,
            outcome=status,
        )
        return self._result(action, status, details, observed_at_ns)

    def _start(
        self,
        action: str,
        promotion_id: str,
        build_id: str,
        active_root: Path,
        observed_at_ns: int,
    ) -> SelfBuildCheckResult:
        promotion_id = _identifier(promotion_id, "promotion_id")
        build_id = _identifier(build_id, "build_id")
        root = Path(active_root).resolve(strict=True)
        if root.is_symlink() or not root.is_dir():
            raise GuardianRuntimeError("active_root must be a real directory")
        existing = self._load()
        if existing is not None:
            existing_build, existing_root, records = existing
            try:
                self._exact_active(records)
            except GuardianRuntimeError:
                details = {
                    "action": action,
                    "build_id": build_id,
                    "reason": "existing_runtime_identity_mismatch",
                }
                return self._result(action, "failed", details, observed_at_ns)
            details = {
                "action": action,
                "build_id": build_id,
                "existing_build_id": existing_build,
                "existing_active_root": str(existing_root),
                "processes": [item.as_dict() for item in records],
            }
            same_runtime = (
                existing_build == build_id
                and existing_root.resolve(strict=False) == root
            )
            if not same_runtime:
                details["reason"] = "runtime_build_or_root_mismatch"
            return self._result(
                action,
                "passed" if same_runtime else "failed",
                details,
                observed_at_ns,
            )
        if self.containment.active(component_id=self.component_id):
            details = {
                "action": action,
                "build_id": build_id,
                "reason": "unattributed_active_runtime",
            }
            return self._result(action, "failed", details, observed_at_ns)
        process, record = self.containment.launch(
            self.argv,
            component_id=self.component_id,
            operation_id=self.operation_id,
            cwd=root,
            environment={"AR_ACTIVE_BUILD_ID": build_id, **self.environment},
            observed_at_ns=observed_at_ns,
        )
        if self.settle_seconds:
            deadline = time.monotonic() + self.settle_seconds
            while process.poll() is None and time.monotonic() < deadline:
                time.sleep(min(0.05, self.settle_seconds))
        observation = observe_process_identity(
            process.pid, observed_at_ns=max(time.time_ns(), observed_at_ns)
        )
        running = (
            process.poll() is None
            and observation.state == "running"
            and observation.process_start_token == record.process_start_token
        )
        if running:
            try:
                self._save(build_id, root, (record,))
            except BaseException:
                self.containment.stop_exact(
                    record,
                    observed_at_ns=max(time.time_ns(), observed_at_ns),
                    graceful_timeout_seconds=0,
                )
                process.wait(timeout=5)
                raise
            self._local_processes[(record.pid, record.process_start_token)] = process
        else:
            self.containment.stop_exact(
                record,
                observed_at_ns=max(time.time_ns(), observed_at_ns),
                graceful_timeout_seconds=0,
            )
            process.wait(timeout=5)
        details = {
            "action": action,
            "build_id": build_id,
            "process": record.as_dict(),
            "exact_process_running": running,
        }
        status = "passed" if running else "failed"
        self._emit(
            level="INFO" if running else "ERROR",
            event_type="self_build.runtime.start",
            message="Started and observed the exact managed runtime process.",
            promotion_id=promotion_id,
            details=details,
            outcome=status,
        )
        return self._result(action, status, details, observed_at_ns)

    def stop_active(
        self, promotion_id: str, expected_build_id: str | None, *, observed_at_ns: int
    ) -> SelfBuildCheckResult:
        return self._stop(
            "stop-active", promotion_id, expected_build_id, observed_at_ns
        )

    def start_active(
        self,
        promotion_id: str,
        build_id: str,
        active_root: Path,
        *,
        observed_at_ns: int,
    ) -> SelfBuildCheckResult:
        return self._start(
            "start-active", promotion_id, build_id, active_root, observed_at_ns
        )

    def stop_failed(
        self, promotion_id: str, build_id: str, *, observed_at_ns: int
    ) -> SelfBuildCheckResult:
        return self._stop(
            "stop-failed",
            promotion_id,
            build_id,
            observed_at_ns,
            absence_ok=True,
        )

    def start_rollback(
        self,
        promotion_id: str,
        build_id: str,
        active_root: Path,
        *,
        observed_at_ns: int,
    ) -> SelfBuildCheckResult:
        return self._start(
            "start-rollback", promotion_id, build_id, active_root, observed_at_ns
        )


@dataclass(frozen=True)
class ContainedRuntimeHealthProbe:
    probe_id: str
    executor_id: str
    expected_build_id: str
    controller: ContainedGuardianRuntimeController

    def __post_init__(self) -> None:
        _identifier(self.probe_id, "probe_id")
        _identifier(self.executor_id, "executor_id")
        _identifier(self.expected_build_id, "expected_build_id")
        if not isinstance(self.controller, ContainedGuardianRuntimeController):
            raise TypeError("controller must be a ContainedGuardianRuntimeController")

    def check(self, active_root: Path, *, observed_at_ns: int) -> SelfBuildCheckResult:
        status, details = self.controller.health(
            expected_build_id=self.expected_build_id,
            expected_active_root=active_root,
            observed_at_ns=observed_at_ns,
        )
        return SelfBuildCheckResult(
            SELF_BUILD_SCHEMA_VERSION,
            self.probe_id,
            self.executor_id,
            status,
            hashlib.sha256(_canonical_json(details)).hexdigest(),
            observed_at_ns,
        )


@dataclass
class GuardianRuntimeShutdownParticipant:
    controller: ContainedGuardianRuntimeController
    participant_id: str = "guardian-runtime"

    def __post_init__(self) -> None:
        _identifier(self.participant_id, "participant_id")
        if not isinstance(self.controller, ContainedGuardianRuntimeController):
            raise TypeError("controller must be a ContainedGuardianRuntimeController")

    def stop(self) -> Mapping[str, Any]:
        build_id = self.controller.active_build_id()
        if build_id is None:
            return {"build_id": None, "status": "already_stopped"}
        result = self.controller.stop_active(
            "distro-shutdown", build_id, observed_at_ns=max(time.time_ns(), 1)
        )
        if result.status != "passed":
            raise GuardianRuntimeError("managed guardian runtime survived shutdown")
        return {
            "build_id": build_id,
            "status": "stopped",
            "evidence_sha256": result.evidence_sha256,
        }


__all__ = [
    "MAX_GUARDIAN_RUNTIME_SETTLE_SECONDS",
    "MAX_GUARDIAN_RUNTIME_STATE_BYTES",
    "ContainedGuardianRuntimeController",
    "ContainedRuntimeHealthProbe",
    "GuardianRuntimeShutdownParticipant",
    "GuardianRuntimeError",
]
