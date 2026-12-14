"""Bounded no-shell native execution under the global resource broker."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import signal
import sqlite3
import stat
import subprocess
import time
import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Any

from .bounded_json import loads_bounded_json
from .distro_containment import ContainedProcessRecord, DistroProcessContainment
from .global_resource_broker import GlobalResourceBroker, GlobalResourceBrokerError
from .global_resource_contracts import (
    MAX_GLOBAL_RESOURCE_JSON_BYTES,
    GlobalResourceLeaseReceipt,
    GlobalResourceRequest,
)
from .model_provider import CancellationSignal
from .log_failure_note import note_failure
from .process_identity import (
    observe_process_identity,
    process_group_execution_absent,
    signal_owned_child_group,
)
from .resource_governed_execution import _retry_resource_cleanup
from .runtime_limits import bounded_native_cpu_launch


class NativeProcessAdmissionRejected(RuntimeError):
    """Admission failed before any native process or reservation was created."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        code = reason.partition(":")[0]
        allowed = {
            "host_pressure_loading", "host_pressure_ram", "host_pressure_vram",
            "host_pressure_cpu", "host_pressure_commit", "host_pressure_stale",
            "host_pressure_sampling", "host_pressure_unknown", "host_pressure_interrupted",
            "insufficient_resources", "unknown_vram_device", "unknown_provider_slot",
            "duplicate_request_id", "unsupported_admission_class",
        }
        self.reason_code = code if code in allowed else "resource_admission_rejected"


NATIVE_PROCESS_RESULT_SCHEMA_VERSION = 1
MAX_NATIVE_PROCESS_ARGUMENTS = 128
MAX_NATIVE_PROCESS_ARGUMENT_CHARS = 32_768
MAX_NATIVE_PROCESS_TIMEOUT_SECONDS = 86_400.0
DEFAULT_NATIVE_PROCESS_LOG_BYTES = 64 * 1024 * 1024
# Native workers are also the execution boundary for CPU media and model
# subprocesses.  The global contract already defines these workload kinds;
# accepting them here preserves their real attribution instead of disguising
# creator work as a generic tool invocation.
_NATIVE_WORKLOAD_KINDS = {
    "build",
    "verification",
    "tool",
    "system",
    "tts",
    "omni",
    "vme",
}
_NATIVE_PROCESS_RESULT_FIELDS = frozenset(
    {
        "schema_version",
        "status",
        "receipt",
        "command_sha256",
        "pid",
        "process_start_token",
        "returncode",
        "started_at_ns",
        "completed_at_ns",
        "log_path",
        "log_bytes",
        "log_sha256",
        "log_truncated",
    }
)
_SHA256_PATTERN = re.compile(r"[0-9a-f]{64}")
_SAFE_ENVIRONMENT = frozenset(
    {
        "CC",
        "CFLAGS",
        "CMAKE_GENERATOR",
        "CMAKE_PREFIX_PATH",
        "CXX",
        "CXXFLAGS",
        "HOME",
        "LANG",
        "LD_LIBRARY_PATH",
        "LOCALAPPDATA",
        "NUMBER_OF_PROCESSORS",
        "PATH",
        "PATHEXT",
        "PKG_CONFIG_PATH",
        "SYSTEMDRIVE",
        "SYSTEMROOT",
        "TEMP",
        "TMP",
        "TMPDIR",
        "USERPROFILE",
        "WINDIR",
    }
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
        raise ValueError("native process result exceeds its JSON limit")
    return encoded


def _command(arguments: Sequence[str]) -> tuple[str, ...]:
    if isinstance(arguments, (str, bytes, bytearray)) or not isinstance(
        arguments, Sequence
    ):
        raise TypeError("arguments must be a sequence of strings")
    if not arguments or len(arguments) > MAX_NATIVE_PROCESS_ARGUMENTS:
        raise ValueError("arguments must contain 1..128 entries")
    normalized: list[str] = []
    for argument in arguments:
        if (
            not isinstance(argument, str)
            or not argument
            or "\x00" in argument
            or len(argument) > MAX_NATIVE_PROCESS_ARGUMENT_CHARS
        ):
            raise ValueError(
                "native process arguments must be bounded nonempty strings"
            )
        normalized.append(argument)
    executable = shutil.which(normalized[0])
    if executable is None:
        candidate = Path(normalized[0]).resolve(strict=False)
        if not candidate.is_file():
            raise ValueError("native process executable is unavailable")
        executable = str(candidate)
    normalized[0] = executable
    return tuple(normalized)


def _environment(overrides: Mapping[str, str] | None) -> dict[str, str]:
    result = {
        name: value
        for name, value in os.environ.items()
        if name.upper() in _SAFE_ENVIRONMENT or name.upper().startswith("LC_")
    }
    if overrides is None:
        return result
    if not isinstance(overrides, Mapping):
        raise TypeError("environment_overrides must be a mapping")
    for name, value in overrides.items():
        if (
            not isinstance(name, str)
            or not name
            or "=" in name
            or "\x00" in name
            or not isinstance(value, str)
            or "\x00" in value
        ):
            raise ValueError("environment overrides must contain valid text pairs")
        result[name] = value
    return result


def _terminate_process_tree(process: subprocess.Popen[bytes]) -> None:
    if os.name == "posix":
        if process.returncode is not None:
            return
        observation = observe_process_identity(
            process.pid, observed_at_ns=max(1, time.time_ns())
        )
        start_token = observation.process_start_token
        if start_token is None:
            raise RuntimeError("native process identity could not be observed for cleanup")
        try:
            signal_owned_child_group(process, start_token, signal.SIGTERM)
        except ProcessLookupError:
            pass
        # Keep the original leader waitable while the group drains. Reaping
        # it at TERM would prevent an identity-safe KILL of remaining members.
        deadline = time.monotonic() + 3
        while not process_group_execution_absent(process.pid):
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                try:
                    signal_owned_child_group(process, start_token, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                break
            time.sleep(min(0.05, remaining))
        process.wait(timeout=5)
        return
    if process.poll() is not None:
        return
    subprocess.run(
        ["taskkill", "/PID", str(process.pid), "/T", "/F"],
        check=False,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        timeout=5,
    )
    if process.poll() is None:
        process.kill()
    process.wait(timeout=5)


def _child_group_stopped(process: subprocess.Popen[bytes]) -> bool:
    if process.poll() is None:
        return False
    if os.name != "posix":
        return True
    # The parent may exit before its launch session has finished tearing down.
    # Recheck the same conservative predicate briefly; uncertainty never releases
    # resources and this observation path never signals a numeric process ID.
    deadline = time.monotonic() + 2.0
    while True:
        if process_group_execution_absent(process.pid):
            return True
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return False
        time.sleep(min(0.05, remaining))


def _regular_directory(path: str | Path, field: str) -> Path:
    requested = Path(path)
    if requested.is_symlink():
        raise ValueError(f"{field} must be a real directory")
    resolved = requested.resolve(strict=True)
    mode = resolved.lstat().st_mode
    if stat.S_ISLNK(mode) or not stat.S_ISDIR(mode):
        raise ValueError(f"{field} must be a real directory")
    return resolved


@dataclass(frozen=True)
class ResourceGovernedNativeProcessResult:
    schema_version: int
    status: str
    receipt: GlobalResourceLeaseReceipt
    command_sha256: str
    pid: int | None
    process_start_token: str | None
    returncode: int | None
    started_at_ns: int
    completed_at_ns: int
    log_path: str
    log_bytes: int
    log_sha256: str
    log_truncated: bool

    def __post_init__(self) -> None:
        if self.schema_version != NATIVE_PROCESS_RESULT_SCHEMA_VERSION:
            raise ValueError("schema_version is unsupported")
        if self.status not in {
            "completed",
            "failed",
            "cancelled",
            "timeout",
            "output_limit",
        }:
            raise ValueError("status is unsupported")
        if not isinstance(self.receipt, GlobalResourceLeaseReceipt):
            object.__setattr__(
                self,
                "receipt",
                GlobalResourceLeaseReceipt.from_dict(self.receipt),
            )
        if _SHA256_PATTERN.fullmatch(self.command_sha256) is None:
            raise ValueError("command_sha256 must be lowercase SHA-256")
        if self.pid is not None and (
            isinstance(self.pid, bool) or not isinstance(self.pid, int) or self.pid < 1
        ):
            raise ValueError("pid must be null or positive")
        if (self.pid is None) != (self.process_start_token is None):
            raise ValueError("pid and process_start_token must appear together")
        if (
            isinstance(self.started_at_ns, bool)
            or not isinstance(self.started_at_ns, int)
            or self.started_at_ns < 1
            or isinstance(self.completed_at_ns, bool)
            or not isinstance(self.completed_at_ns, int)
            or self.completed_at_ns < self.started_at_ns
        ):
            raise ValueError("completed_at_ns cannot precede started_at_ns")
        if (
            not isinstance(self.log_path, str)
            or not self.log_path
            or len(self.log_path) > 4096
            or isinstance(self.log_bytes, bool)
            or not isinstance(self.log_bytes, int)
            or self.log_bytes < 0
            or _SHA256_PATTERN.fullmatch(self.log_sha256) is None
            or not isinstance(self.log_truncated, bool)
        ):
            raise ValueError("log evidence is invalid")
        if self.log_truncated != (self.status == "output_limit"):
            raise ValueError("log_truncated must match output_limit status")
        if self.status == "completed" and self.returncode != 0:
            raise ValueError("completed native process must have returncode zero")

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "status": self.status,
            "receipt": self.receipt.as_dict(),
            "command_sha256": self.command_sha256,
            "pid": self.pid,
            "process_start_token": self.process_start_token,
            "returncode": self.returncode,
            "started_at_ns": self.started_at_ns,
            "completed_at_ns": self.completed_at_ns,
            "log_path": self.log_path,
            "log_bytes": self.log_bytes,
            "log_sha256": self.log_sha256,
            "log_truncated": self.log_truncated,
        }

    def to_json(self) -> bytes:
        return _canonical_json(self.as_dict())

    @classmethod
    def from_dict(cls, value: Any) -> "ResourceGovernedNativeProcessResult":
        if not isinstance(value, Mapping):
            raise TypeError("native process result must be an object")
        if frozenset(value) != _NATIVE_PROCESS_RESULT_FIELDS:
            raise ValueError("native process result has incorrect fields")
        return cls(
            schema_version=value["schema_version"],
            status=value["status"],
            receipt=GlobalResourceLeaseReceipt.from_dict(value["receipt"]),
            command_sha256=value["command_sha256"],
            pid=value["pid"],
            process_start_token=value["process_start_token"],
            returncode=value["returncode"],
            started_at_ns=value["started_at_ns"],
            completed_at_ns=value["completed_at_ns"],
            log_path=value["log_path"],
            log_bytes=value["log_bytes"],
            log_sha256=value["log_sha256"],
            log_truncated=value["log_truncated"],
        )

    @classmethod
    def from_json(cls, data: bytes | str) -> "ResourceGovernedNativeProcessResult":
        return cls.from_dict(
            loads_bounded_json(data, max_bytes=MAX_GLOBAL_RESOURCE_JSON_BYTES)
        )


class ResourceGovernedNativeProcessRunner:
    """Run one explicit argv with exact resource, process, and log ownership."""

    def __init__(
        self,
        broker: GlobalResourceBroker,
        log_root: str | Path,
        *,
        max_log_bytes: int = DEFAULT_NATIVE_PROCESS_LOG_BYTES,
        clock_ns: Callable[[], int] = time.time_ns,
        containment: DistroProcessContainment | None = None,
    ) -> None:
        if not isinstance(broker, GlobalResourceBroker):
            raise TypeError("broker must be a GlobalResourceBroker")
        if (
            isinstance(max_log_bytes, bool)
            or not isinstance(max_log_bytes, int)
            or not 1 <= max_log_bytes <= DEFAULT_NATIVE_PROCESS_LOG_BYTES
        ):
            raise ValueError("max_log_bytes is outside the supported bound")
        if not callable(clock_ns):
            raise TypeError("clock_ns must be callable")
        if containment is not None and not isinstance(
            containment, DistroProcessContainment
        ):
            raise TypeError("containment must be a DistroProcessContainment or null")
        self.broker = broker
        self.log_root = Path(log_root).resolve(strict=False)
        self.log_root.mkdir(parents=True, exist_ok=True, mode=0o700)
        if self.log_root.is_symlink() or not self.log_root.is_dir():
            raise ValueError("log_root must be a real directory")
        self.max_log_bytes = max_log_bytes
        self.clock_ns = clock_ns
        self.containment = containment

    def run(
        self,
        resource_request: GlobalResourceRequest,
        arguments: Sequence[str],
        *,
        cwd: str | Path,
        timeout_seconds: float,
        cancellation: CancellationSignal | None = None,
        environment_overrides: Mapping[str, str] | None = None,
        pressure_wait_seconds: float = 30.0,
        wait_for_shortage: bool = False,
        steps_down: tuple[str, ...] = (),
        whole_cpu_set: bool = False,
    ) -> ResourceGovernedNativeProcessResult:
        return self._run(
            resource_request,
            arguments,
            cwd=cwd,
            timeout_seconds=timeout_seconds,
            cancellation=cancellation,
            environment_overrides=environment_overrides,
            admitted_receipt=None,
            release_receipt=True,
            pressure_wait_seconds=pressure_wait_seconds,
            wait_for_shortage=wait_for_shortage,
            steps_down=steps_down,
            whole_cpu_set=whole_cpu_set,
        )

    def run_admitted(
        self,
        admitted_receipt: GlobalResourceLeaseReceipt,
        arguments: Sequence[str],
        *,
        cwd: str | Path,
        timeout_seconds: float,
        cancellation: CancellationSignal | None = None,
        environment_overrides: Mapping[str, str] | None = None,
    ) -> ResourceGovernedNativeProcessResult:
        """Execute one scheduler-admitted receipt without reserving twice."""

        if not isinstance(admitted_receipt, GlobalResourceLeaseReceipt):
            raise TypeError("admitted_receipt must be a GlobalResourceLeaseReceipt")
        try:
            return self._run(
                admitted_receipt.request,
                arguments,
                cwd=cwd,
                timeout_seconds=timeout_seconds,
                cancellation=cancellation,
                environment_overrides=environment_overrides,
                admitted_receipt=admitted_receipt,
                release_receipt=True,
            )
        except BaseException:
            try:
                view = self.broker.lease_view(admitted_receipt.lease_id)
                if view.status == "active":
                    _retry_resource_cleanup(
                        self._release, receipt=admitted_receipt,
                        reason="admitted_native_preflight_failed",
                    )
            except (GlobalResourceBrokerError, sqlite3.Error) as error:
                note_failure("native_process.lease_release_failed",
                             "A native process's resource claim could not be released after a failed run, so it "
                             "may stay held until it expires.",
                             component="resource_governed_native_process", error=error,
                             code="native_process.lease_release_failed", kind="resource",
                             correlation={"operation_id": admitted_receipt.request.operation_id})
                pass
            raise

    def run_borrowed(
        self,
        admitted_receipt: GlobalResourceLeaseReceipt,
        arguments: Sequence[str],
        *,
        execution_id: str,
        cwd: str | Path,
        timeout_seconds: float,
        cancellation: CancellationSignal | None = None,
        environment_overrides: Mapping[str, str] | None = None,
    ) -> ResourceGovernedNativeProcessResult:
        """Run a nested process without releasing its caller-owned H2 lease.

        The exact process incarnation is still bound, contained, stopped, and
        confirmed through the broker.  This narrow path exists for mediated
        tools that execute inside an already admitted workload; ownership of
        that workload lease remains with the outer operation.
        """

        if not isinstance(admitted_receipt, GlobalResourceLeaseReceipt):
            raise TypeError("admitted_receipt must be a GlobalResourceLeaseReceipt")
        if (
            not isinstance(execution_id, str)
            or not execution_id
            or len(execution_id) > 256
            or "\x00" in execution_id
        ):
            raise ValueError("execution_id must be bounded nonempty text")
        return self._run(
            admitted_receipt.request,
            arguments,
            cwd=cwd,
            timeout_seconds=timeout_seconds,
            cancellation=cancellation,
            environment_overrides=environment_overrides,
            admitted_receipt=admitted_receipt,
            release_receipt=False,
            log_identity=execution_id,
        )

    def _run(
        self,
        resource_request: GlobalResourceRequest,
        arguments: Sequence[str],
        *,
        cwd: str | Path,
        timeout_seconds: float,
        cancellation: CancellationSignal | None,
        environment_overrides: Mapping[str, str] | None,
        admitted_receipt: GlobalResourceLeaseReceipt | None,
        release_receipt: bool,
        log_identity: str | None = None,
        pressure_wait_seconds: float = 30.0,
        wait_for_shortage: bool = False,
        steps_down: tuple[str, ...] = (),
        whole_cpu_set: bool = False,
    ) -> ResourceGovernedNativeProcessResult:
        if not isinstance(resource_request, GlobalResourceRequest):
            raise TypeError("resource_request must be a GlobalResourceRequest")
        if resource_request.workload_kind not in _NATIVE_WORKLOAD_KINDS:
            raise ValueError("resource request is not a native-process workload")
        if (
            isinstance(timeout_seconds, bool)
            or not isinstance(timeout_seconds, (int, float))
            or not 0.1 <= timeout_seconds <= MAX_NATIVE_PROCESS_TIMEOUT_SECONDS
        ):
            raise ValueError("timeout_seconds is outside the supported bound")
        if cancellation is not None and cancellation.is_set():
            raise RuntimeError(
                "native process execution was cancelled before admission"
            )
        minimum_lease_ns = int(float(timeout_seconds) * 1_000_000_000) + (
            5 * 1_000_000_000
        )
        if resource_request.lease_duration_ns < minimum_lease_ns:
            raise ValueError(
                "resource lease must exceed native timeout by at least five seconds"
            )
        command = _command(arguments)
        command_sha256 = hashlib.sha256(
            json.dumps(
                command,
                ensure_ascii=False,
                allow_nan=False,
                separators=(",", ":"),
            ).encode("utf-8")
        ).hexdigest()
        working_directory = _regular_directory(cwd, "cwd")
        environment = _environment(environment_overrides)
        launch_command, environment = bounded_native_cpu_launch(
            command, environment, cpu_millicores=resource_request.requested.cpu_millicores,
            operation_id=resource_request.operation_id, whole_set=whole_cpu_set,
        )
        execution_deadline = time.monotonic() + float(timeout_seconds)
        if admitted_receipt is None:
            pressure_deadline = min(execution_deadline, time.monotonic() + pressure_wait_seconds)
            while True:
                if cancellation is not None and cancellation.is_set():
                    raise RuntimeError("native process cancelled while waiting for system headroom")
                admitted = self.broker.admit(resource_request, now_ns=self.clock_ns())
                if admitted.admitted and admitted.receipt is not None:
                    break
                reason = admitted.reason or "global resource admission rejected"
                remaining = pressure_deadline - time.monotonic()
                # steps_down names the refusals the caller answers by asking for less.
                waits = (reason.startswith("host_pressure_") and not reason.startswith(steps_down)) or (
                    wait_for_shortage and reason.startswith("insufficient_resources"))
                if not waits or remaining <= 0:
                    raise NativeProcessAdmissionRejected(reason)
                # No process or reservation exists yet. Recheck fresh headroom,
                # keeping cancellation responsive and preserving the same request.
                retry_at = time.monotonic() + min(1.0, remaining)
                while time.monotonic() < retry_at:
                    if cancellation is not None and cancellation.is_set():
                        raise RuntimeError("native process cancelled while waiting for system headroom")
                    time.sleep(min(0.05, max(0.0, retry_at-time.monotonic())))
            receipt = admitted.receipt
            # Observation can take time. A cancellation or deadline reached
            # during admission must release the lease without spawning a child.
            cancelled = cancellation is not None and cancellation.is_set()
            if cancelled or time.monotonic() >= execution_deadline:
                self._release(receipt, "native_admission_cancelled" if cancelled else "native_admission_timeout")
                raise RuntimeError("native process cancelled while waiting for system headroom" if cancelled
                                   else "native process timed out while waiting for system headroom")
        else:
            if admitted_receipt.request != resource_request:
                raise ValueError(
                    "admitted receipt request differs from execution request"
                )
            view = self.broker.lease_view(admitted_receipt.lease_id)
            if (
                view.status != "active"
                or view.receipt.fencing_token != admitted_receipt.fencing_token
                or view.receipt.request != resource_request
            ):
                raise GlobalResourceBrokerError(
                    "admitted native-process receipt is no longer active and exact"
                )
            receipt = admitted_receipt
        log_material = resource_request.to_json()
        if log_identity is not None:
            log_material += b"\x00" + log_identity.encode("utf-8")
        log_name = (
            f"{resource_request.workload_kind}-"
            f"{hashlib.sha256(log_material).hexdigest()[:24]}.log"
        )
        log_path = self.log_root / log_name
        if log_path.exists() or log_path.is_symlink():
            if release_receipt:
                self._release(receipt, "native_log_conflict")
            raise FileExistsError(f"native process log already exists: {log_path}")

        process: subprocess.Popen[bytes] | None = None
        process_start_token: str | None = None
        process_bound = False
        process_stopped = False
        launch_guard_id: str | None = None
        contained_record: ContainedProcessRecord | None = None
        primary_error: BaseException | None = None
        status = "failed"
        started_at_ns = self.clock_ns()
        completed_at_ns = started_at_ns
        temporary_path: Path | None = None
        returncode: int | None = None
        try:
            if admitted_receipt is not None:
                # Replay preserves the lease, but isn't fresh permission to
                # start a heavy process. Borrowed memory is already resident.
                pressure_deadline = min(execution_deadline, time.monotonic() + 30.0)
                while True:
                    if cancellation is not None and cancellation.is_set():
                        raise RuntimeError("native process cancelled while waiting for system headroom")
                    reason = self.broker.effect_headroom(receipt, additional_allocation=release_receipt)
                    if cancellation is not None and cancellation.is_set():
                        raise RuntimeError("native process cancelled while waiting for system headroom")
                    remaining = pressure_deadline-time.monotonic()
                    if time.monotonic() >= execution_deadline:
                        raise RuntimeError("native process timed out while waiting for system headroom")
                    if reason is None:
                        break
                    if not reason.startswith("host_pressure_") or remaining <= 0:
                        raise RuntimeError(reason)
                    retry_at = time.monotonic() + min(1.0, remaining)
                    while time.monotonic() < retry_at:
                        if cancellation is not None and cancellation.is_set():
                            raise RuntimeError("native process cancelled while waiting for system headroom")
                        time.sleep(min(0.05, max(0.0, retry_at-time.monotonic())))
            with NamedTemporaryFile(
                mode="w+b",
                dir=self.log_root,
                prefix=".native-process-",
                delete=False,
            ) as log_stream:
                temporary_path = Path(log_stream.name)
                creationflags = 0
                if os.name == "nt":
                    creationflags = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
                # A child exists before its start token can be observed. Keep a
                # durable reservation guard across that gap, including a crash.
                guard_id = "native-launch/" + uuid.uuid4().hex
                self.broker.bind_activity(
                    receipt, activity_kind="native_process_launch",
                    activity_id=guard_id, now_ns=self.clock_ns(),
                )
                launch_guard_id = guard_id
                process = subprocess.Popen(
                    launch_command,
                    cwd=working_directory,
                    env=environment,
                    stdin=subprocess.DEVNULL,
                    stdout=log_stream,
                    stderr=subprocess.STDOUT,
                    shell=False,
                    start_new_session=os.name == "posix",
                    creationflags=creationflags,
                )
                observation = observe_process_identity(
                    process.pid,
                    observed_at_ns=self.clock_ns(),
                )
                if (
                    observation.state != "running"
                    or observation.process_start_token is None
                ):
                    raise RuntimeError("native process identity could not be observed")
                process_start_token = observation.process_start_token
                self.broker.bind_process(
                    receipt,
                    pid=process.pid,
                    process_start_token=process_start_token,
                    # Popen creates a POSIX session; the broker verifies its
                    # exact leader before persisting recovery evidence.
                    process_group_id=process.pid if os.name == "posix" else None,
                    now_ns=observation.observed_at_ns,
                )
                process_bound = True
                self.broker.confirm_activity_stopped(
                    lease_id=receipt.lease_id, fencing_token=receipt.fencing_token,
                    owner_instance_id=receipt.request.owner_instance_id,
                    operation_id=receipt.request.operation_id,
                    activity_kind="native_process_launch", activity_id=launch_guard_id,
                    now_ns=self.clock_ns(), reason="native_process_identity_bound",
                )
                launch_guard_id = None
                if self.containment is not None:
                    group_id = (
                        os.getpgid(process.pid)
                        if os.name == "posix"
                        else process.pid
                    )
                    contained_record = self.containment.register(
                        component_id="resource-native-process",
                        operation_id=receipt.request.operation_id,
                        pid=process.pid,
                        process_owner=process,
                        process_group_id=group_id,
                        observed_at_ns=observation.observed_at_ns,
                        identity_observation=observation,
                    )
                    if (
                        contained_record.process_start_token
                        != process_start_token
                    ):
                        raise RuntimeError(
                            "native process containment identity differs from resource identity"
                        )
                deadline = execution_deadline
                while process.poll() is None:
                    if cancellation is not None and cancellation.is_set():
                        status = "cancelled"
                        _terminate_process_tree(process)
                        break
                    if os.fstat(log_stream.fileno()).st_size > self.max_log_bytes:
                        status = "output_limit"
                        _terminate_process_tree(process)
                        break
                    if time.monotonic() >= deadline:
                        status = "timeout"
                        _terminate_process_tree(process)
                        break
                    time.sleep(0.05)
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    _terminate_process_tree(process)
                    process.wait(timeout=5)
                process_stopped = _child_group_stopped(process)
                if not process_stopped:
                    raise RuntimeError("native process group cleanup unconfirmed; resource reservation retained")
                returncode = int(process.returncode or 0)
                if status == "failed":
                    status = "completed" if returncode == 0 else "failed"
                log_stream.flush()
                os.fsync(log_stream.fileno())
                if os.fstat(log_stream.fileno()).st_size > self.max_log_bytes:
                    status = "output_limit"
            completed_at_ns = self.clock_ns()
            self.broker.recover_expired(now_ns=completed_at_ns)
            if self.broker.lease_view(receipt.lease_id).status != "active":
                raise RuntimeError(
                    "native process result completed after its resource lease expired"
                )
        except BaseException as error:
            primary_error = error
            if process is not None:
                try:
                    if process.poll() is None:
                        _terminate_process_tree(process)
                    # Termination requested is not proof the exact child exited.
                    process.wait(timeout=5)
                    process_stopped = _child_group_stopped(process)
                    if not process_stopped:
                        raise RuntimeError("native process group cleanup remains unconfirmed")
                except BaseException as cleanup_error:
                    primary_error.add_note(
                        "Native child cleanup unconfirmed; resource reservation retained: "
                        + str(cleanup_error)
                    )
            completed_at_ns = self.clock_ns()
        finally:
            if launch_guard_id is not None and (process is None or process_stopped):
                # Each cleanup write retries a transient SQLite busy once and
                # catches SQLite failures, so one never skips the steps below
                # (process confirmation, lease release and the log rename).
                try:
                    _retry_resource_cleanup(
                        self.broker.confirm_activity_stopped,
                        lease_id=receipt.lease_id, fencing_token=receipt.fencing_token,
                        owner_instance_id=receipt.request.owner_instance_id,
                        operation_id=receipt.request.operation_id,
                        activity_kind="native_process_launch", activity_id=launch_guard_id,
                        now_ns=self.clock_ns(), reason="native_child_absent_or_reaped",
                    )
                except (GlobalResourceBrokerError, sqlite3.Error) as cleanup_error:
                    if primary_error is None:
                        primary_error = cleanup_error
                    else:
                        primary_error.add_note(f"Native launch guard cleanup failed: {cleanup_error}")
            if (
                process_bound
                and process_stopped
                and process is not None
                and process_start_token is not None
            ):
                try:
                    _retry_resource_cleanup(
                        self.broker.confirm_process_stopped,
                        lease_id=receipt.lease_id,
                        fencing_token=receipt.fencing_token,
                        owner_instance_id=receipt.request.owner_instance_id,
                        operation_id=receipt.request.operation_id,
                        pid=process.pid,
                        process_start_token=process_start_token,
                        now_ns=self.clock_ns(),
                        reason=f"native_process_{status}",
                    )
                except (GlobalResourceBrokerError, sqlite3.Error) as cleanup_error:
                    if primary_error is None:
                        primary_error = cleanup_error
                    elif hasattr(primary_error, "add_note"):
                        primary_error.add_note(
                            f"native process cleanup confirmation failed: {cleanup_error}"
                        )
            if self.containment is not None and contained_record is not None:
                try:
                    _, survivor = self.containment.stop_exact(
                        contained_record,
                        observed_at_ns=max(self.clock_ns(), 1),
                        graceful_timeout_seconds=0,
                    )
                    if survivor is not None:
                        process_stopped = False
                        raise RuntimeError(
                            "native process survived terminal lifecycle reporting"
                        )
                except BaseException as cleanup_error:
                    process_stopped = False
                    if primary_error is None:
                        primary_error = cleanup_error
                    elif hasattr(primary_error, "add_note"):
                        primary_error.add_note(
                            "native process containment cleanup failed: "
                            f"{cleanup_error}"
                        )
            if release_receipt and (process is None or process_stopped):
                try:
                    _retry_resource_cleanup(
                        self._release, receipt=receipt, reason=f"native_process_{status}",
                    )
                except (GlobalResourceBrokerError, sqlite3.Error) as release_error:
                    if primary_error is None:
                        primary_error = release_error
                    elif hasattr(primary_error, "add_note"):
                        primary_error.add_note(
                            f"native process resource release failed: {release_error}"
                        )
            # W19.5 review P1-4: record exact termination proof on any raised error so callers (e.g. hosted media)
            # never delete inputs while an unconfirmed probe or worker process may still be using them.
            if primary_error is not None:
                try:
                    setattr(
                        primary_error,
                        "native_process_stopped",
                        process is None or process_stopped,
                    )
                except (AttributeError, TypeError):
                    pass

        if temporary_path is None or not temporary_path.is_file():
            if primary_error is not None:
                raise primary_error
            raise RuntimeError("native process log was not created")
        log_truncated = status == "output_limit"
        if log_truncated and temporary_path.stat().st_size > self.max_log_bytes:
            with temporary_path.open("r+b") as stream:
                stream.truncate(self.max_log_bytes)
                stream.flush()
                os.fsync(stream.fileno())
        log_bytes = temporary_path.stat().st_size
        digest = hashlib.sha256()
        with temporary_path.open("rb") as stream:
            while chunk := stream.read(1024 * 1024):
                digest.update(chunk)
        os.replace(temporary_path, log_path)
        if primary_error is not None:
            raise primary_error
        return ResourceGovernedNativeProcessResult(
            schema_version=NATIVE_PROCESS_RESULT_SCHEMA_VERSION,
            status=status,
            receipt=receipt,
            command_sha256=command_sha256,
            pid=None if process is None else process.pid,
            process_start_token=process_start_token,
            returncode=returncode,
            started_at_ns=started_at_ns,
            completed_at_ns=completed_at_ns,
            log_path=str(log_path),
            log_bytes=log_bytes,
            log_sha256=digest.hexdigest(),
            log_truncated=log_truncated,
        )

    def _release(self, receipt: GlobalResourceLeaseReceipt, reason: str) -> None:
        self.broker.release(
            lease_id=receipt.lease_id,
            fencing_token=receipt.fencing_token,
            owner_instance_id=receipt.request.owner_instance_id,
            operation_id=receipt.request.operation_id,
            now_ns=self.clock_ns(),
            reason=reason,
        )


__all__ = [
    "DEFAULT_NATIVE_PROCESS_LOG_BYTES",
    "MAX_NATIVE_PROCESS_ARGUMENTS",
    "MAX_NATIVE_PROCESS_ARGUMENT_CHARS",
    "MAX_NATIVE_PROCESS_TIMEOUT_SECONDS",
    "NATIVE_PROCESS_RESULT_SCHEMA_VERSION",
    "NativeProcessAdmissionRejected",
    "ResourceGovernedNativeProcessResult",
    "ResourceGovernedNativeProcessRunner",
]
