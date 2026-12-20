"""Exact composition of reviewed acquisition and transactional native install."""

from __future__ import annotations

import hashlib
import os
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .component_transaction import (
    ComponentPlanRejectedError,
    ComponentTransactionExecutor,
)
from .global_resource_contracts import GlobalResourceRequest
from .native_artifact_acquisition import QualifiedNativeArtifactAcquirer
from .native_component_usage import native_component_mutation_guard
from .operation_debug_log import OperationDebugLog
from .optional_components import (
    OptionalComponentPlanner,
    OptionalComponentStateAuthority,
)
from .qualified_native_component import (
    NativeComponentProbe,
    QualifiedNativeArchiveInstallDriver,
    QualifiedNativeComponentLock,
    resolve_qualified_native_component_lock,
)


NATIVE_COMPONENT_INSTALLATION_SCHEMA_VERSION = 1

_OPERATION_ID = re.compile(r"\A[A-Za-z0-9][A-Za-z0-9._:-]{0,127}\Z")
_SHA256 = re.compile(r"\A[0-9a-f]{64}\Z")
_PLAN_DIGEST = re.compile(r"\Asha256:[0-9a-f]{64}\Z")
_TRANSACTION_ID = re.compile(r"\Atx-[0-9a-f]{32}\Z")
_ACQUISITION_ID = re.compile(r"\Aacquire-[0-9a-f]{48}\Z")

NativeComponentLockResolver = Callable[
    [str], tuple[Path, QualifiedNativeComponentLock]
]


class NativeComponentInstallationError(RuntimeError):
    """A reviewed exact native component could not be composed safely."""


@dataclass(frozen=True)
class NativeComponentInstallationReceipt:
    schema_version: int
    installation_id: str
    component_id: str
    qualified_lock_sha256: str
    operation_id: str
    plan_digest: str
    status: str
    transaction_id: str | None
    state_revision: int
    acquisition_id: str | None
    artifact_path: str | None
    artifact_sha256: str | None
    cache_hit: bool | None
    h2_lease_id: str | None

    def __post_init__(self) -> None:
        if self.schema_version != NATIVE_COMPONENT_INSTALLATION_SCHEMA_VERSION:
            raise ValueError("native component installation schema is unsupported")
        if re.fullmatch(r"install-[0-9a-f]{48}", self.installation_id) is None:
            raise ValueError("installation_id is invalid")
        if not isinstance(self.component_id, str) or not self.component_id:
            raise ValueError("component_id is invalid")
        if _SHA256.fullmatch(self.qualified_lock_sha256) is None:
            raise ValueError("qualified_lock_sha256 is invalid")
        if _OPERATION_ID.fullmatch(self.operation_id) is None:
            raise ValueError("operation_id is invalid")
        if _PLAN_DIGEST.fullmatch(self.plan_digest) is None:
            raise ValueError("plan_digest is invalid")
        if self.status not in {"installed", "no_changes"}:
            raise ValueError("installation status is invalid")
        if (
            isinstance(self.state_revision, bool)
            or not isinstance(self.state_revision, int)
            or self.state_revision < 0
        ):
            raise ValueError("state_revision is invalid")
        acquired = (
            self.acquisition_id,
            self.artifact_path,
            self.artifact_sha256,
            self.cache_hit,
        )
        if self.status == "installed":
            if (
                self.transaction_id is None
                or _TRANSACTION_ID.fullmatch(self.transaction_id) is None
                or self.acquisition_id is None
                or _ACQUISITION_ID.fullmatch(self.acquisition_id) is None
                or self.artifact_path is None
                or not Path(self.artifact_path).is_absolute()
                or self.artifact_sha256 is None
                or _SHA256.fullmatch(self.artifact_sha256) is None
                or not isinstance(self.cache_hit, bool)
            ):
                raise ValueError("installed receipt lacks exact acquisition evidence")
        elif self.transaction_id is not None or any(item is not None for item in acquired):
            raise ValueError("no-change receipt cannot claim acquisition or mutation")
        if self.h2_lease_id is not None and not self.h2_lease_id:
            raise ValueError("h2_lease_id cannot be empty")

    def as_dict(self) -> dict[str, Any]:
        return {field: getattr(self, field) for field in self.__dataclass_fields__}


class QualifiedNativeComponentInstaller:
    """Bind catalog lock, reviewed plan, H2 acquisition, probe, and commit."""

    def __init__(
        self,
        *,
        state_authority: OptionalComponentStateAuthority,
        operation_log: OperationDebugLog,
        acquirer: QualifiedNativeArtifactAcquirer,
        install_root: str | Path,
        probe: NativeComponentProbe,
        lock_resolver: NativeComponentLockResolver = (
            resolve_qualified_native_component_lock
        ),
    ) -> None:
        if not isinstance(state_authority, OptionalComponentStateAuthority):
            raise TypeError("state_authority must be OptionalComponentStateAuthority")
        if not isinstance(operation_log, OperationDebugLog):
            raise TypeError("operation_log must be OperationDebugLog")
        if not isinstance(acquirer, QualifiedNativeArtifactAcquirer):
            raise TypeError("acquirer must be QualifiedNativeArtifactAcquirer")
        if not callable(getattr(probe, "verify", None)):
            raise TypeError("probe must implement NativeComponentProbe")
        if not callable(lock_resolver):
            raise TypeError("lock_resolver must be callable")
        self.state_authority = state_authority
        self.operation_log = operation_log
        self.acquirer = acquirer
        self.install_root = Path(os.path.abspath(os.fspath(install_root)))
        self.probe = probe
        self.lock_resolver = lock_resolver
        self.planner = OptionalComponentPlanner(
            state_authority.catalog,
            operation_log=operation_log,
        )

    def _catalog_entry(self, lock: QualifiedNativeComponentLock) -> Mapping[str, Any]:
        matches = [
            item
            for item in self.state_authority.catalog["components"]
            if item["id"] == lock.component_id
        ]
        if len(matches) != 1:
            raise NativeComponentInstallationError(
                "native component does not have one catalog entry"
            )
        entry = matches[0]
        target = entry["target"]
        if (
            entry["install_method"] != "native_archive"
            or entry["compatibility"]["environment"] != "native_executable"
            or target["qualification_status"] != "qualified"
            or target["version"] != lock.target_version
            or target["ref"] != lock.target_ref
            or entry["estimate"]["download_bytes"] != lock.artifact_bytes
        ):
            raise NativeComponentInstallationError(
                "native component lock differs from its qualified catalog target"
            )
        _path, catalog_lock = self.lock_resolver(target["source"])
        if catalog_lock.lock_sha256 != lock.lock_sha256:
            raise NativeComponentInstallationError(
                "native component lock differs from the catalog-owned lock"
            )
        return entry

    def _plan(self, lock, *, confirmed):
        from .native_installed_authority import native_generation_binding
        state = self.state_authority.observe()
        return self.planner.plan([lock.component_id], state=state,
            expensive_work_confirmed=confirmed,
            native_generations={lock.component_id: native_generation_binding(state, lock, self.install_root)})

    def plan(self, lock: QualifiedNativeComponentLock) -> dict[str, Any]:
        """Return the exact no-side-effect plan that must be reviewed."""

        if not isinstance(lock, QualifiedNativeComponentLock):
            raise TypeError("lock must be QualifiedNativeComponentLock")
        self._catalog_entry(lock)
        return self._plan(lock, confirmed=False)

    @staticmethod
    def _receipt(
        lock: QualifiedNativeComponentLock,
        operation_id: str,
        result: Mapping[str, Any],
        acquisition: Any | None,
    ) -> NativeComponentInstallationReceipt:
        plan_digest = str(result["plan_digest"])
        identity = hashlib.sha256(
            (lock.lock_sha256 + operation_id + plan_digest).encode("utf-8")
        ).hexdigest()[:48]
        return NativeComponentInstallationReceipt(
            NATIVE_COMPONENT_INSTALLATION_SCHEMA_VERSION,
            f"install-{identity}",
            lock.component_id,
            lock.lock_sha256,
            operation_id,
            plan_digest,
            str(result["status"]),
            result.get("transaction_id"),
            int(result["state_revision"]),
            None if acquisition is None else acquisition.acquisition_id,
            None if acquisition is None else acquisition.artifact_path,
            None if acquisition is None else acquisition.artifact_sha256,
            None if acquisition is None else acquisition.cache_hit,
            None if acquisition is None else acquisition.lease_id,
        )

    def install(
        self,
        lock: QualifiedNativeComponentLock,
        reviewed_plan: Mapping[str, Any],
        request: GlobalResourceRequest,
        *,
        confirmed: bool,
        operation_id: str,
        timeout_seconds: float = 300,
    ) -> NativeComponentInstallationReceipt:
        """Execute one exact reviewed plan without a shell or bypass route."""

        if not isinstance(lock, QualifiedNativeComponentLock):
            raise TypeError("lock must be QualifiedNativeComponentLock")
        if not isinstance(confirmed, bool):
            raise TypeError("confirmed must be a boolean")
        if not confirmed:
            raise NativeComponentInstallationError(
                "native component installation requires explicit user confirmation"
            )
        if not isinstance(request, GlobalResourceRequest):
            raise TypeError("request must be GlobalResourceRequest")
        if _OPERATION_ID.fullmatch(operation_id) is None:
            raise NativeComponentInstallationError("operation_id is invalid")
        if request.operation_id != operation_id:
            raise NativeComponentInstallationError(
                "H2 acquisition request must share the installation operation_id"
            )
        self._catalog_entry(lock)
        if not isinstance(reviewed_plan, Mapping):
            raise TypeError("reviewed_plan must be a mapping")
        if reviewed_plan.get("selected_components") != [lock.component_id]:
            raise NativeComponentInstallationError(
                "reviewed plan does not select the exact native component"
            )
        confirmation = reviewed_plan.get("confirmation")
        if not isinstance(confirmation, Mapping) or not isinstance(
            confirmation.get("confirmed"), bool
        ):
            raise NativeComponentInstallationError(
                "reviewed plan has no exact confirmation state"
            )
        current_plan = self._plan(lock, confirmed=bool(confirmation["confirmed"]))
        if dict(reviewed_plan) != current_plan:
            raise ComponentPlanRejectedError(
                "reviewed native component plan is stale or was modified"
            )
        if not current_plan.get("execution_ready", False):
            raise ComponentPlanRejectedError(
                "reviewed native component plan is not ready for execution"
            )
        component = next(
            item for item in current_plan["components"] if item["id"] == lock.component_id
        )
        requires_artifact = component["action"] in {"install", "update"}
        with self.operation_log.operation(
            event_type="components.native.install",
            component="native-component-installer",
            message="Qualified native component installation",
            correlation={
                "component_id": lock.component_id,
                "operation_id": operation_id,
                "qualified_lock_sha256": lock.lock_sha256,
            },
            details={
                "plan_digest": current_plan["plan_digest"],
                "action": component["action"],
                "confirmed": confirmed,
            },
        ):
            acquisition = None
            drivers = {}
            # Recovery/cleanup never reads the archive. Retain the exact driver
            # even for a no-change plan so an interrupted committed install can
            # finish cleanup without downloading or probing again.
            archive_path = self.acquirer.cache_root / "sha256" / lock.artifact_sha256 / lock.artifact_file_name
            if requires_artifact:
                # Refuse before downloading when already in use. The tree
                # driver repeats the fence at mutation to close the launch race.
                with native_component_mutation_guard(self.install_root, lock.component_id, allow_pending=True):
                    pass
                acquisition = self.acquirer.acquire(
                    lock,
                    request,
                    confirmed=confirmed,
                    timeout_seconds=timeout_seconds,
                )
                archive_path = acquisition.artifact_path
            driver = QualifiedNativeArchiveInstallDriver(
                lock=lock,
                archive_path=archive_path,
                install_root=self.install_root,
                probe=self.probe,
                installed_catalog=self.state_authority.catalog,
                operation_id=operation_id,
            )
            drivers[driver.driver_key] = driver
            executor = ComponentTransactionExecutor(
                state_authority=self.state_authority,
                operation_log=self.operation_log,
                drivers=drivers,
            )
            result = executor.execute(current_plan, operation_id=operation_id)
            return self._receipt(lock, operation_id, result, acquisition)


__all__ = [
    "NATIVE_COMPONENT_INSTALLATION_SCHEMA_VERSION",
    "NativeComponentInstallationError",
    "NativeComponentInstallationReceipt",
    "NativeComponentLockResolver",
    "QualifiedNativeComponentInstaller",
]
