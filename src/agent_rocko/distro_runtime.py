"""One exact lifecycle composition for the portable Agent Rocko distro."""

from __future__ import annotations

import os
import re
import stat
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .distro_containment import (
    DistroContainmentError,
    DistroProcessContainment,
    DistroShutdownCoordinator,
    DistroShutdownParticipant,
    DistroShutdownIncomplete,
    DistroShutdownReceipt,
    LinuxCgroupV2Containment,
)

# Source170: after an incomplete pass, how long the shutdown keeps retrying by itself before telling the person.
SHUTDOWN_TOTAL_SECONDS = 30.0  # Source172: one budget for the whole shutdown, first pass included.
SHUTDOWN_RETRY_PAUSE_SECONDS = 2.0
from .operation_debug_log import OperationDebugLog
from .global_resource_broker import GlobalResourceBroker
from .global_resource_configuration import GlobalResourceConfiguration
from .private_worker_lifecycle import (
    PrivateWorkerLifecycleAuthority,
    PrivateWorkerShutdownParticipant,
)
from .resource_shutdown import GlobalResourceShutdownParticipant


DISTRO_INSTANCE_FILENAME = "distro-instance-id"
DISTRO_CONTAINMENT_DATABASE = "lifecycle/distro-containment.sqlite3"
PRIVATE_WORKER_DATABASE = "lifecycle/private-workers.sqlite3"
_SAFE_INSTANCE_ID = re.compile(r"\A[A-Za-z0-9][A-Za-z0-9._-]{0,127}\Z")
_TRUE_VALUES = frozenset({"1", "true", "yes", "on"})
_FALSE_VALUES = frozenset({"", "0", "false", "no", "off"})
_SUPPORTED_CGROUP_V2_ROOTS = (
    Path("/sys/fs/cgroup"),
    Path("/sys/fs/cgroup/unified"),
)


def _environment_flag(name: str) -> bool:
    value = os.environ.get(name, "").strip().lower()
    if value in _TRUE_VALUES:
        return True
    if value in _FALSE_VALUES:
        return False
    raise ValueError(f"{name} must be a boolean environment flag")


def _instance_id(value: str) -> str:
    if not isinstance(value, str) or _SAFE_INSTANCE_ID.fullmatch(value) is None:
        raise ValueError("distro instance ID must be a filesystem-safe identifier")
    return value


def _read_instance_file(path: Path) -> str | None:
    if not path.exists() and not path.is_symlink():
        return None
    mode = path.lstat().st_mode
    if stat.S_ISLNK(mode) or not stat.S_ISREG(mode):
        raise DistroContainmentError("distro instance file must be a real file")
    with path.open("rb") as stream:
        payload = stream.read(130)
    if len(payload) > 129:
        raise DistroContainmentError("distro instance file exceeds its byte limit")
    try:
        return _instance_id(payload.decode("ascii").strip())
    except UnicodeDecodeError as error:
        raise DistroContainmentError(
            "distro instance file must contain ASCII"
        ) from error


@dataclass(frozen=True)
class DistroRuntimeComposition:
    """Stable product identity, log, exact process registry, and shutdown ID."""

    instance_id: str
    state_root: Path
    run_root: Path
    log_root: Path
    operation_log: OperationDebugLog
    containment: DistroProcessContainment
    private_workers: PrivateWorkerLifecycleAuthority
    resource_broker: GlobalResourceBroker | None
    resource_configuration: GlobalResourceConfiguration | None
    shutdown_id: str
    cgroup_path: Path | None

    @classmethod
    def from_environment(cls) -> "DistroRuntimeComposition":
        if os.name == "posix":
            default_state_root = Path("/var/lib/agent-rocko")
            default_run_root = Path("/run/agent-rocko")
            default_log_root = Path("/var/log/agent-rocko")
        else:
            default_state_root = Path.cwd() / "state"
            default_run_root = Path.cwd() / "run"
            default_log_root = Path.cwd() / "logs"
        state_root = Path(
            os.environ.get("AR_STATE_ROOT", str(default_state_root))
        ).resolve(strict=False)
        run_root = Path(
            os.environ.get("AR_RUN_ROOT", str(default_run_root))
        ).resolve(strict=False)
        log_root = Path(
            os.environ.get("AR_LOG_ROOT", str(default_log_root))
        ).resolve(strict=False)
        require_cgroup = _environment_flag("AR_REQUIRE_CGROUP_V2")
        configured_id = os.environ.get("AR_DISTRO_INSTANCE_ID", "").strip()
        file_id = _read_instance_file(run_root / DISTRO_INSTANCE_FILENAME)
        if configured_id:
            instance_id = _instance_id(configured_id)
            if file_id is not None and file_id != instance_id:
                raise DistroContainmentError(
                    "environment and file distro instance IDs disagree"
                )
        elif file_id is not None:
            instance_id = file_id
        elif require_cgroup:
            raise DistroContainmentError(
                "packaged runtime requires an explicit distro instance ID"
            )
        else:
            instance_id = f"development-{os.getpid()}-{time.time_ns()}"

        cgroup_value = os.environ.get("AR_WORKLOAD_CGROUP", "").strip()
        cgroup_root_value = os.environ.get("AR_CGROUP_V2_ROOT", "").strip()
        cgroup_path: Path | None = None
        backend = None
        if cgroup_value:
            cgroup_path = Path(os.path.abspath(cgroup_value))
            if require_cgroup:
                if not cgroup_root_value:
                    raise DistroContainmentError(
                        "packaged runtime requires its explicit cgroup-v2 root"
                    )
                cgroup_root = Path(os.path.abspath(cgroup_root_value))
                if cgroup_root not in _SUPPORTED_CGROUP_V2_ROOTS:
                    raise DistroContainmentError(
                        "packaged cgroup-v2 root is not a supported Linux layout"
                    )
                expected = cgroup_root / "agent-rocko" / instance_id / "workloads"
                if cgroup_path != expected:
                    raise DistroContainmentError(
                        "packaged workload cgroup does not match the distro instance"
                    )
            backend = LinuxCgroupV2Containment(cgroup_path)
        elif require_cgroup:
            raise DistroContainmentError(
                "packaged runtime requires its cgroup-v2 workload leaf"
            )

        operation_log = OperationDebugLog(log_root)
        containment = DistroProcessContainment(
            state_root / DISTRO_CONTAINMENT_DATABASE,
            distro_instance_id=instance_id,
            operation_log=operation_log,
            backend=backend,
        )
        private_workers = PrivateWorkerLifecycleAuthority(
            state_root / PRIVATE_WORKER_DATABASE,
            containment=containment,
            build_id=os.environ.get("AR_BUILD_ID", "development"),
            instance_id=instance_id,
            operation_log=operation_log,
        )
        from .harness_bootstrap import (
            global_resource_broker_enabled,
            global_resource_broker_from_environment,
        )

        resource_broker = None
        resource_configuration = None
        if global_resource_broker_enabled():
            resource_bootstrap = global_resource_broker_from_environment(
                state_root=state_root,
                log_root=log_root,
            )
            resource_broker = resource_bootstrap.broker
            resource_configuration = resource_bootstrap.configuration
        composition = cls(
            instance_id=instance_id,
            state_root=state_root,
            run_root=run_root,
            log_root=log_root,
            operation_log=operation_log,
            containment=containment,
            private_workers=private_workers,
            resource_broker=resource_broker,
            resource_configuration=resource_configuration,
            shutdown_id=f"shutdown-{instance_id}",
            cgroup_path=cgroup_path,
        )
        operation_log.emit(
            level="INFO",
            event_type="distro.runtime.composed",
            component="distro.runtime",
            message="Composed one exact Agent Rocko distro lifecycle authority.",
            correlation={"distro_instance_id": instance_id},
            details={
                "state_root": str(state_root),
                "run_root": str(run_root),
                "log_root": str(log_root),
                "cgroup_path": None if cgroup_path is None else str(cgroup_path),
                "cgroup_v2_root": cgroup_root_value or None,
                "cgroup_required": require_cgroup,
            },
            outcome="ready",
            durable=True,
        )
        return composition

    def coordinator(
        self, participants: Sequence[DistroShutdownParticipant] = ()
    ) -> DistroShutdownCoordinator:
        normalized = list(participants)
        if not any(
            participant.participant_id == "private-workers"
            for participant in normalized
        ):
            normalized.append(PrivateWorkerShutdownParticipant(self.private_workers))
        if self.resource_broker is not None and not any(
            participant.participant_id == "resources-finalizer"
            for participant in normalized
        ):
            normalized.append(
                GlobalResourceShutdownParticipant(
                    self.resource_broker,
                    self.containment,
                )
            )
        from .host_resource_pressure import WindowsHostCounterShutdownParticipant
        if not any(participant.participant_id == 'windows-resource-counter'
                   for participant in normalized):
            normalized.append(WindowsHostCounterShutdownParticipant())
        return DistroShutdownCoordinator(self.containment, normalized)

    def shutdown(
        self,
        participants: Sequence[DistroShutdownParticipant] = (),
        *,
        started_at_ns: int | None = None,
    ) -> DistroShutdownReceipt:
        return self.coordinator(participants).shutdown(
            self.shutdown_id,
            started_at_ns=max(time.time_ns(), 1)
            if started_at_ns is None
            else started_at_ns,
        )

    def shutdown_with_retry(
        self,
        participants: Sequence[DistroShutdownParticipant] = (),
        *,
        started_at_ns: int | None = None,
        clock=time.monotonic,
        sleep=time.sleep,
    ) -> DistroShutdownReceipt:
        """Source170: retry an incomplete shutdown, as a second Shut down press would.

        Source172: the retries get what's left of SHUTDOWN_TOTAL_SECONDS, counted from before the first pass.
        """
        deadline = clock() + SHUTDOWN_TOTAL_SECONDS
        while True:
            try:
                return self.shutdown(participants, started_at_ns=started_at_ns)
            except DistroShutdownIncomplete:
                if clock() + SHUTDOWN_RETRY_PAUSE_SECONDS > deadline:
                    raise
                sleep(SHUTDOWN_RETRY_PAUSE_SECONDS)
                started_at_ns = None

    def as_dict(self) -> Mapping[str, Any]:
        return {
            "instance_id": self.instance_id,
            "shutdown_id": self.shutdown_id,
            "state_root": str(self.state_root),
            "run_root": str(self.run_root),
            "log_root": str(self.log_root),
            "cgroup_path": (
                None if self.cgroup_path is None else str(self.cgroup_path)
            ),
            "global_resource_broker": (
                "enabled" if self.resource_broker is not None else "disabled"
            ),
            "global_resource_configuration": (
                "enabled" if self.resource_configuration is not None else "disabled"
            ),
        }


__all__ = [
    "DISTRO_CONTAINMENT_DATABASE",
    "DISTRO_INSTANCE_FILENAME",
    "PRIVATE_WORKER_DATABASE",
    "DistroRuntimeComposition",
]
