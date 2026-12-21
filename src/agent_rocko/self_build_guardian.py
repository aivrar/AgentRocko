"""Independent restart-recoverable promotion guardian for sealed H4 builds."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import stat
import tempfile
import time
from collections.abc import Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterator, Protocol

from .bounded_json import loads_bounded_json, read_bounded_bytes
from .contract_spine.candidate_delta import CandidateQualification
from .durable_operation_graph import DurableOperationGraphAuthority
from .operation_debug_log import OperationDebugLog
from .self_build_workspace import (
    SELF_BUILD_SCHEMA_VERSION,
    SelfBuildCandidateBuild,
    SelfBuildTreeSnapshot,
    SelfBuildWorkspaceAssembler,
)


MAX_GUARDIAN_JOURNAL_BYTES = 2 * 1024 * 1024
MAX_GUARDIAN_CHECKS = 512
GUARDIAN_CHECK_STATUSES = ("passed", "failed")
GUARDIAN_PHASES = (
    "prepared",
    "stopping",
    "activating",
    "active",
    "migrating",
    "starting",
    "health_checked",
    "resuming",
    "rolling_back",
    "rolled_back",
    "recovery_required",
    "completed",
)

_ID = re.compile(r"\A[A-Za-z0-9][A-Za-z0-9._:/-]{0,255}\Z")
_SHA256 = re.compile(r"\A[0-9a-f]{64}\Z")


class SelfBuildGuardianError(RuntimeError):
    """Base promotion guardian failure."""


class SelfBuildGuardianRejected(SelfBuildGuardianError):
    """Raised before activation when qualification or identity is insufficient."""


class SelfBuildGuardianRecoveryRequired(SelfBuildGuardianError):
    """Raised when automatic rollback/recovery cannot close safely."""


def _identifier(value: Any, field: str) -> str:
    if not isinstance(value, str) or _ID.fullmatch(value) is None:
        raise ValueError(f"{field} must be a bounded opaque identifier")
    return value


def _sha256(value: Any, field: str) -> str:
    if not isinstance(value, str) or _SHA256.fullmatch(value) is None:
        raise ValueError(f"{field} must be lowercase SHA-256")
    return value


def _positive(value: Any, field: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValueError(f"{field} must be a positive integer")
    return value


def _canonical_json(value: Any) -> bytes:
    result = json.dumps(
        value,
        ensure_ascii=False,
        allow_nan=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    if len(result) > MAX_GUARDIAN_JOURNAL_BYTES:
        raise ValueError("guardian JSON exceeds its byte limit")
    return result


def _filesystem_token(identifier: str) -> str:
    _identifier(identifier, "identifier")
    return hashlib.sha256(identifier.encode("utf-8")).hexdigest()


def _ids(value: Any, field: str) -> tuple[str, ...]:
    if isinstance(value, (str, bytes, bytearray)) or not isinstance(value, Sequence):
        raise TypeError(f"{field} must be an array")
    result = tuple(sorted(_identifier(item, field) for item in value))
    if len(result) > MAX_GUARDIAN_CHECKS or len(result) != len(set(result)):
        raise ValueError(f"{field} exceeds its bound or contains duplicates")
    return result


def _atomic_write(path: Path, payload: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    if path.parent.is_symlink() or path.is_symlink():
        raise SelfBuildGuardianError("guardian journal path cannot be a symlink")
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{path.name}.", suffix=".tmp", dir=path.parent
    )
    temporary = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(_canonical_json(dict(payload)))
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        try:
            temporary.unlink()
        except FileNotFoundError:
            pass


def _remove_managed(path: Path, root: Path) -> None:
    resolved = path.resolve(strict=False)
    managed = root.resolve(strict=False)
    if resolved == managed or managed not in resolved.parents:
        raise SelfBuildGuardianError("managed release path escaped its root")
    if not path.exists():
        return
    if path.is_symlink() or not path.is_dir():
        raise SelfBuildGuardianError("managed release target must be a real directory")
    _make_tree_writable(path)
    shutil.rmtree(path)


def _make_tree_writable(root: Path) -> None:
    """Make only one already-validated managed tree removable."""

    for directory, names, files in os.walk(root, topdown=True, followlinks=False):
        current = Path(directory)
        if current.is_symlink():
            raise SelfBuildGuardianError("managed release tree contains a symlink")
        os.chmod(current, 0o700)
        for name in (*names, *files):
            target = current / name
            if target.is_symlink():
                raise SelfBuildGuardianError("managed release tree contains a symlink")
            os.chmod(target, 0o700 if target.is_dir() else 0o600)


def _seal_tree_read_only(root: Path) -> None:
    """Seal a verified release so runtime code cannot mutate in place."""

    directories: list[Path] = []
    for directory, names, files in os.walk(root, topdown=True, followlinks=False):
        current = Path(directory)
        if current.is_symlink():
            raise SelfBuildGuardianError("managed release tree contains a symlink")
        directories.append(current)
        for name in names:
            target = current / name
            if target.is_symlink() or not target.is_dir():
                raise SelfBuildGuardianError("managed release directory is unsafe")
        for name in files:
            target = current / name
            if target.is_symlink() or not target.is_file():
                raise SelfBuildGuardianError("managed release file is unsafe")
            os.chmod(target, stat.S_IREAD)
    for directory in reversed(directories):
        os.chmod(directory, stat.S_IREAD | stat.S_IEXEC)


def _replace_sealed_directory(source: Path, target: Path) -> None:
    """Replace one sealed directory across parents on POSIX without widening other bits."""
    if os.name != "posix":
        os.replace(source, target)
        return
    flags = os.O_RDONLY | os.O_DIRECTORY | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(source, flags)
    mode: int | None = None
    try:
        mode = stat.S_IMODE(os.fstat(fd).st_mode)
        if not (mode & stat.S_IWUSR):
            os.fchmod(fd, mode | stat.S_IWUSR)
        os.replace(source, target)
    finally:
        try:
            if mode is not None and not (mode & stat.S_IWUSR):
                os.fchmod(fd, mode)
        finally:
            os.close(fd)


@dataclass(frozen=True)
class SelfBuildCheckResult:
    schema_version: int
    check_id: str
    executor_id: str
    status: str
    evidence_sha256: str
    observed_at_ns: int

    def __post_init__(self) -> None:
        if self.schema_version != SELF_BUILD_SCHEMA_VERSION:
            raise ValueError("schema_version is unsupported")
        _identifier(self.check_id, "check_id")
        _identifier(self.executor_id, "executor_id")
        if self.status not in GUARDIAN_CHECK_STATUSES:
            raise ValueError("check status is unsupported")
        _sha256(self.evidence_sha256, "evidence_sha256")
        _positive(self.observed_at_ns, "observed_at_ns")

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "check_id": self.check_id,
            "executor_id": self.executor_id,
            "status": self.status,
            "evidence_sha256": self.evidence_sha256,
            "observed_at_ns": self.observed_at_ns,
        }


@dataclass(frozen=True)
class SelfBuildMigration:
    schema_version: int
    migration_id: str
    from_schema: str
    to_schema: str
    reversible: bool
    apply_artifact_sha256: str
    rollback_artifact_sha256: str

    def __post_init__(self) -> None:
        if self.schema_version != SELF_BUILD_SCHEMA_VERSION:
            raise ValueError("schema_version is unsupported")
        for field in ("migration_id", "from_schema", "to_schema"):
            _identifier(getattr(self, field), field)
        if self.from_schema == self.to_schema:
            raise ValueError("migration schemas must differ")
        if not isinstance(self.reversible, bool):
            raise TypeError("reversible must be a boolean")
        _sha256(self.apply_artifact_sha256, "apply_artifact_sha256")
        _sha256(self.rollback_artifact_sha256, "rollback_artifact_sha256")
        if not self.reversible:
            raise ValueError(
                "automatic self-build promotion requires reversible migrations"
            )

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "migration_id": self.migration_id,
            "from_schema": self.from_schema,
            "to_schema": self.to_schema,
            "reversible": self.reversible,
            "apply_artifact_sha256": self.apply_artifact_sha256,
            "rollback_artifact_sha256": self.rollback_artifact_sha256,
        }


@dataclass(frozen=True)
class SelfBuildPromotionRequest:
    schema_version: int
    promotion_id: str
    guardian_id: str
    operation_id: str
    checkpoint_id: str
    expected_active_build_id: str | None
    build: SelfBuildCandidateBuild
    qualification: CandidateQualification
    preactivation_checks: tuple[SelfBuildCheckResult, ...]
    health_probe_ids: tuple[str, ...]
    migrations: tuple[SelfBuildMigration, ...]
    requested_at_ns: int

    def __post_init__(self) -> None:
        if self.schema_version != SELF_BUILD_SCHEMA_VERSION:
            raise ValueError("schema_version is unsupported")
        for field in ("promotion_id", "guardian_id", "operation_id", "checkpoint_id"):
            _identifier(getattr(self, field), field)
        if self.expected_active_build_id is not None:
            _identifier(self.expected_active_build_id, "expected_active_build_id")
        if not isinstance(self.build, SelfBuildCandidateBuild):
            raise TypeError("build must be a SelfBuildCandidateBuild")
        if not isinstance(self.qualification, CandidateQualification):
            raise TypeError("qualification must be a CandidateQualification")
        if not isinstance(self.preactivation_checks, tuple) or any(
            not isinstance(item, SelfBuildCheckResult)
            for item in self.preactivation_checks
        ):
            raise TypeError("preactivation_checks contains an invalid value")
        if len(self.preactivation_checks) > MAX_GUARDIAN_CHECKS:
            raise ValueError("preactivation_checks exceeds its bound")
        check_ids = [item.check_id for item in self.preactivation_checks]
        if len(check_ids) != len(set(check_ids)):
            raise ValueError("preactivation check IDs must be unique")
        object.__setattr__(
            self,
            "health_probe_ids",
            _ids(self.health_probe_ids, "health_probe_id"),
        )
        if not self.health_probe_ids:
            raise ValueError("health_probe_ids cannot be empty")
        if not isinstance(self.migrations, tuple) or any(
            not isinstance(item, SelfBuildMigration) for item in self.migrations
        ):
            raise TypeError("migrations contains an invalid value")
        if len({item.migration_id for item in self.migrations}) != len(self.migrations):
            raise ValueError("migration IDs must be unique")
        _positive(self.requested_at_ns, "requested_at_ns")

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "promotion_id": self.promotion_id,
            "guardian_id": self.guardian_id,
            "operation_id": self.operation_id,
            "checkpoint_id": self.checkpoint_id,
            "expected_active_build_id": self.expected_active_build_id,
            "build": self.build.as_dict(),
            "qualification": self.qualification.as_dict(),
            "preactivation_checks": [
                item.as_dict() for item in self.preactivation_checks
            ],
            "health_probe_ids": list(self.health_probe_ids),
            "migrations": [item.as_dict() for item in self.migrations],
            "requested_at_ns": self.requested_at_ns,
        }

    def sha256(self) -> str:
        return hashlib.sha256(_canonical_json(self.as_dict())).hexdigest()


class GuardianHealthProbe(Protocol):
    probe_id: str

    def check(
        self, active_root: Path, *, observed_at_ns: int
    ) -> SelfBuildCheckResult: ...


class GuardianOperationResumer(Protocol):
    def resume(self, operation_id: str, checkpoint_id: str, command_id: str) -> str: ...


class GuardianRuntimeController(Protocol):
    """Independent exact-process restart boundary used by the guardian."""

    def stop_active(
        self, promotion_id: str, expected_build_id: str | None, *, observed_at_ns: int
    ) -> SelfBuildCheckResult: ...

    def start_active(
        self,
        promotion_id: str,
        build_id: str,
        active_root: Path,
        *,
        observed_at_ns: int,
    ) -> SelfBuildCheckResult: ...

    def stop_failed(
        self, promotion_id: str, build_id: str, *, observed_at_ns: int
    ) -> SelfBuildCheckResult: ...

    def start_rollback(
        self,
        promotion_id: str,
        build_id: str,
        active_root: Path,
        *,
        observed_at_ns: int,
    ) -> SelfBuildCheckResult: ...


class GuardianMigrationExecutor(Protocol):
    """Idempotent reversible external-state migration, never a code-tree edit."""

    def apply(
        self,
        migration: SelfBuildMigration,
        active_root: Path,
        *,
        command_id: str,
        observed_at_ns: int,
    ) -> str: ...

    def rollback(
        self,
        migration: SelfBuildMigration,
        active_root: Path,
        *,
        command_id: str,
        observed_at_ns: int,
    ) -> str: ...


@dataclass(frozen=True)
class FileHashHealthProbe:
    probe_id: str
    executor_id: str
    relative_path: str
    expected_sha256: str

    def __post_init__(self) -> None:
        _identifier(self.probe_id, "probe_id")
        _identifier(self.executor_id, "executor_id")
        if (
            not isinstance(self.relative_path, str)
            or not self.relative_path
            or "\\" in self.relative_path
            or self.relative_path.startswith("/")
            or ".." in Path(self.relative_path).parts
        ):
            raise ValueError("relative_path must be normalized and contained")
        _sha256(self.expected_sha256, "expected_sha256")

    def check(self, active_root: Path, *, observed_at_ns: int) -> SelfBuildCheckResult:
        root = active_root.resolve(strict=False)
        target = (root / self.relative_path).resolve(strict=False)
        if root not in target.parents or target.is_symlink() or not target.is_file():
            status = "failed"
            evidence = hashlib.sha256(b"missing-or-unsafe").hexdigest()
        else:
            observed = hashlib.sha256(target.read_bytes()).hexdigest()
            status = "passed" if observed == self.expected_sha256 else "failed"
            evidence = observed
        return SelfBuildCheckResult(
            SELF_BUILD_SCHEMA_VERSION,
            self.probe_id,
            self.executor_id,
            status,
            evidence,
            observed_at_ns,
        )


class DurableOperationResumer:
    """Resume the original objective through its existing operation authority."""

    def __init__(
        self, operations: Mapping[str, DurableOperationGraphAuthority]
    ) -> None:
        if not isinstance(operations, Mapping) or any(
            not isinstance(key, str)
            or not isinstance(value, DurableOperationGraphAuthority)
            for key, value in operations.items()
        ):
            raise TypeError("operations must map IDs to operation authorities")
        self.operations = dict(operations)

    def resume(self, operation_id: str, checkpoint_id: str, command_id: str) -> str:
        operation = self.operations.get(operation_id)
        if operation is None:
            raise SelfBuildGuardianError("original operation is unavailable")
        snapshot = operation.snapshot()
        if snapshot is None:
            raise SelfBuildGuardianError("original operation is missing")
        if snapshot.checkpoint_id != checkpoint_id:
            snapshot = operation.bind_checkpoint(
                checkpoint_id,
                expected_operation_revision=snapshot.revision,
                observed_at_ns=max(snapshot.updated_at_ns + 1, 1),
                command_id=command_id + "/checkpoint",
            ).snapshot
        if snapshot.status == "paused":
            snapshot = operation.change_status(
                "active",
                expected_operation_revision=snapshot.revision,
                observed_at_ns=snapshot.updated_at_ns + 1,
                command_id=command_id + "/resume",
            ).snapshot
        elif snapshot.status != "active":
            raise SelfBuildGuardianError(
                "original operation is not resumable after promotion"
            )
        return snapshot.sha256()


class ManagedReleaseDriver:
    """Same-filesystem active-tree swap with an exact rollback backup."""

    def __init__(
        self,
        release_root: str | Path,
        assembler: SelfBuildWorkspaceAssembler,
    ) -> None:
        self.release_root = Path(os.path.abspath(os.fspath(release_root)))
        self.assembler = assembler
        self.active_root = self.release_root / "active"
        self.staging_root = self.release_root / ".staging"
        self.backup_root = self.release_root / ".backups"
        for path in (self.release_root, self.staging_root, self.backup_root):
            path.mkdir(parents=True, exist_ok=True, mode=0o700)
            if path.is_symlink() or not path.is_dir():
                raise SelfBuildGuardianError("release roots must be real directories")

    def _paths(self, promotion_id: str) -> tuple[Path, Path]:
        token = _filesystem_token(_identifier(promotion_id, "promotion_id"))
        return self.staging_root / token, self.backup_root / token

    def active_build_id(self) -> str | None:
        receipt = self.release_root / "active-build.json"
        if not receipt.exists():
            return None
        value = loads_bounded_json(
            read_bounded_bytes(receipt, max_bytes=65_536), max_bytes=65_536
        )
        if not isinstance(value, Mapping) or set(value) != {"build_id", "tree_sha256"}:
            raise SelfBuildGuardianError("active build receipt is invalid")
        _identifier(value["build_id"], "active build_id")
        _sha256(value["tree_sha256"], "active tree_sha256")
        return value["build_id"]

    def bootstrap_active(
        self,
        *,
        build_id: str,
        source_root: str | Path,
        tree: SelfBuildTreeSnapshot,
    ) -> dict[str, Any]:
        """Install the first exact healthy release before transactional updates."""

        _identifier(build_id, "build_id")
        if not isinstance(tree, SelfBuildTreeSnapshot):
            raise TypeError("tree must be a SelfBuildTreeSnapshot")
        if self.active_root.exists() or self.active_build_id() is not None:
            raise SelfBuildGuardianError("active release is already bootstrapped")
        self.active_root.mkdir()
        try:
            self.assembler.copy_snapshot(source_root, self.active_root, tree)
            observed = self.assembler.inspect_tree(self.active_root)
            if observed != tree:
                raise SelfBuildGuardianError("bootstrapped active tree differs")
            _seal_tree_read_only(self.active_root)
            _atomic_write(
                self.release_root / "active-build.json",
                {"build_id": build_id, "tree_sha256": observed.tree_sha256},
            )
            return {"build_id": build_id, "tree_sha256": observed.tree_sha256}
        except BaseException:
            if self.active_root.exists():
                _remove_managed(self.active_root, self.release_root)
            raise

    def prepare(self, request: SelfBuildPromotionRequest) -> dict[str, Any]:
        self.assembler.verify_build(request.build)
        stage, backup = self._paths(request.promotion_id)
        prior_present = self.active_root.exists()
        prior_build_id = self.active_build_id()
        if prior_present != (prior_build_id is not None):
            raise SelfBuildGuardianError(
                "active release tree and active build identity disagree"
            )
        if backup.exists():
            raise SelfBuildGuardianError("promotion backup already exists")
        if stage.exists():
            observed = self.assembler.inspect_tree(stage)
            if observed != request.build.tree:
                raise SelfBuildGuardianError("existing promotion stage differs")
        else:
            stage.mkdir()
            self.assembler.copy_snapshot(
                Path(request.build.immutable_path), stage, request.build.tree
            )
            observed = self.assembler.inspect_tree(stage)
            if observed != request.build.tree:
                raise SelfBuildGuardianError("copied promotion stage differs")
            _seal_tree_read_only(stage)
        return {
            "promotion_id": request.promotion_id,
            "build_id": request.build.build_id,
            "tree_sha256": request.build.tree.tree_sha256,
            "stage": str(stage),
            "backup": str(backup),
            "prior_present": prior_present,
            "prior_build_id": prior_build_id,
        }

    def activate(self, receipt: Mapping[str, Any]) -> dict[str, Any]:
        stage, backup = self._paths(receipt["promotion_id"])
        if self.active_root.exists() and stage.exists():
            if backup.exists():
                raise SelfBuildGuardianError("promotion backup collision")
            _replace_sealed_directory(self.active_root, backup)
        if stage.exists():
            _replace_sealed_directory(stage, self.active_root)
        observed = self.assembler.inspect_tree(self.active_root)
        if observed.tree_sha256 != receipt["tree_sha256"]:
            raise SelfBuildGuardianError("activated tree hash mismatch")
        _seal_tree_read_only(self.active_root)
        _atomic_write(
            self.release_root / "active-build.json",
            {"build_id": receipt["build_id"], "tree_sha256": receipt["tree_sha256"]},
        )
        return dict(receipt)

    def rollback(self, receipt: Mapping[str, Any]) -> dict[str, Any]:
        stage, backup = self._paths(receipt["promotion_id"])
        if self.active_root.exists():
            observed = self.assembler.inspect_tree(self.active_root)
            if observed.tree_sha256 == receipt["tree_sha256"]:
                _remove_managed(self.active_root, self.release_root)
        if backup.exists() and not self.active_root.exists():
            _replace_sealed_directory(backup, self.active_root)
        if stage.exists():
            _remove_managed(stage, self.release_root)
        active_receipt = self.release_root / "active-build.json"
        if self.active_root.exists():
            _seal_tree_read_only(self.active_root)
            observed = self.assembler.inspect_tree(self.active_root)
            _atomic_write(
                active_receipt,
                {
                    "build_id": receipt["prior_build_id"],
                    "tree_sha256": observed.tree_sha256,
                },
            )
        else:
            try:
                active_receipt.unlink()
            except FileNotFoundError:
                pass
        return dict(receipt)

    def cleanup(self, receipt: Mapping[str, Any]) -> None:
        stage, backup = self._paths(receipt["promotion_id"])
        for path in (stage, backup):
            if path.exists():
                _remove_managed(path, self.release_root)


class SelfBuildPromotionGuardian:
    """Validate, activate, health-check, resume, or roll back one promotion."""

    def __init__(
        self,
        state_root: str | Path,
        *,
        release_driver: ManagedReleaseDriver,
        health_probes: Mapping[str, GuardianHealthProbe],
        operation_resumer: GuardianOperationResumer,
        runtime_controller: GuardianRuntimeController,
        migration_executor: GuardianMigrationExecutor | None = None,
        operation_log: OperationDebugLog | None = None,
    ) -> None:
        self.root = (
            Path(os.path.abspath(os.fspath(state_root))) / "self-build" / "guardian"
        )
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.release_driver = release_driver
        self.health_probes = dict(health_probes)
        self.operation_resumer = operation_resumer
        required_runtime_methods = (
            "stop_active",
            "start_active",
            "stop_failed",
            "start_rollback",
        )
        if not all(
            callable(getattr(runtime_controller, name, None))
            for name in required_runtime_methods
        ):
            raise TypeError("runtime_controller does not implement guardian lifecycle")
        self.runtime_controller = runtime_controller
        if migration_executor is not None and not all(
            callable(getattr(migration_executor, name, None))
            for name in ("apply", "rollback")
        ):
            raise TypeError("migration_executor must provide apply and rollback")
        self.migration_executor = migration_executor
        if operation_log is not None and not isinstance(
            operation_log, OperationDebugLog
        ):
            raise TypeError("operation_log must be an OperationDebugLog or null")
        self.operation_log = operation_log
        self.lock_path = self.root / "promotion.lock"
        for key, probe in self.health_probes.items():
            if not isinstance(key, str) or probe.probe_id != key:
                raise ValueError("health probe keys must match probe_id")

    @contextmanager
    def _lock(self) -> Iterator[None]:
        descriptor = os.open(self.lock_path, os.O_CREAT | os.O_RDWR, 0o600)
        try:
            if os.name == "nt":
                import msvcrt

                if os.fstat(descriptor).st_size == 0:
                    os.write(descriptor, b"\0")
                os.lseek(descriptor, 0, os.SEEK_SET)
                msvcrt.locking(descriptor, msvcrt.LK_LOCK, 1)
            else:
                import fcntl

                fcntl.flock(descriptor, fcntl.LOCK_EX)
            try:
                yield
            finally:
                if os.name == "nt":
                    os.lseek(descriptor, 0, os.SEEK_SET)
                    msvcrt.locking(descriptor, msvcrt.LK_UNLCK, 1)
                else:
                    fcntl.flock(descriptor, fcntl.LOCK_UN)
        finally:
            os.close(descriptor)

    def _path(self, promotion_id: str) -> Path:
        token = _filesystem_token(_identifier(promotion_id, "promotion_id"))
        return self.root / f"{token}.json"

    def _emit(
        self,
        *,
        level: str,
        event_type: str,
        message: str,
        promotion_id: str,
        details: Mapping[str, Any] | None = None,
        outcome: str | None = None,
        durable: bool = False,
    ) -> None:
        if self.operation_log is None:
            return
        self.operation_log.emit(
            level=level,
            event_type=event_type,
            component="self_build.guardian",
            message=message,
            correlation={"promotion_id": promotion_id},
            details=details,
            outcome=outcome,
            durable=durable,
        )

    def _write(self, journal: Mapping[str, Any]) -> dict[str, Any]:
        value = dict(journal)
        if value.get("phase") not in GUARDIAN_PHASES:
            raise SelfBuildGuardianError("guardian journal phase is invalid")
        _atomic_write(self._path(value["promotion_id"]), value)
        self._emit(
            level="INFO",
            event_type="self_build.promotion.phase",
            message="Persisted a guardian promotion phase.",
            promotion_id=value["promotion_id"],
            details={
                "phase": value["phase"],
                "request_sha256": value.get("request_sha256"),
                "error_type": value.get("error_type"),
                "rollback_error_type": value.get("rollback_error_type"),
            },
            outcome=value["phase"],
            durable=True,
        )
        return value

    def _load(self, promotion_id: str) -> dict[str, Any]:
        path = self._path(promotion_id)
        value = loads_bounded_json(
            read_bounded_bytes(path, max_bytes=MAX_GUARDIAN_JOURNAL_BYTES),
            max_bytes=MAX_GUARDIAN_JOURNAL_BYTES,
        )
        if not isinstance(value, Mapping):
            raise SelfBuildGuardianError("guardian journal must be an object")
        return dict(value)

    def load(self, promotion_id: str) -> dict[str, Any]:
        return self._load(promotion_id)

    def _validate_request(self, request: SelfBuildPromotionRequest) -> None:
        qualification = request.qualification
        if qualification.status != "qualified" or qualification.review is None:
            raise SelfBuildGuardianRejected("candidate is not independently qualified")
        if qualification.delta.candidate_type != "code_build":
            raise SelfBuildGuardianRejected("candidate is not a sealed code build")
        if qualification.delta.candidate_id != request.build.candidate_id:
            raise SelfBuildGuardianRejected("candidate/build identity mismatch")
        payload = qualification.delta.payload
        if not isinstance(payload, Mapping) or set(payload) != {
            "build_sha256",
            "plan_sha256",
            "sbom_sha256",
        }:
            raise SelfBuildGuardianRejected(
                "candidate payload has incorrect build fields"
            )
        expected = {
            "build_sha256": request.build.sha256(),
            "plan_sha256": request.build.plan_sha256,
            "sbom_sha256": request.build.sbom_sha256,
        }
        if dict(payload) != expected:
            raise SelfBuildGuardianRejected(
                "candidate payload differs from sealed build"
            )
        participant_ids = {
            qualification.delta.proposer_id,
            *(item.evaluator_id for item in qualification.evaluations),
            qualification.review.reviewer_id,
        }
        if request.guardian_id in participant_ids:
            raise SelfBuildGuardianRejected("promotion guardian must be independent")
        checks = {item.check_id: item for item in request.preactivation_checks}
        if set(checks) != set(request.build.required_check_ids):
            raise SelfBuildGuardianRejected(
                "preactivation checks differ from build requirements"
            )
        if any(item.status != "passed" for item in checks.values()):
            raise SelfBuildGuardianRejected("a required preactivation check failed")
        if any(
            item.executor_id == qualification.delta.proposer_id
            for item in checks.values()
        ):
            raise SelfBuildGuardianRejected(
                "proposer cannot execute qualification checks"
            )
        if request.migrations and self.migration_executor is None:
            raise SelfBuildGuardianRejected(
                "declared migrations require an explicit reversible migration executor"
            )

    @staticmethod
    def _require_passed_runtime_result(
        value: SelfBuildCheckResult, action: str
    ) -> SelfBuildCheckResult:
        if not isinstance(value, SelfBuildCheckResult):
            raise SelfBuildGuardianError(
                f"runtime controller returned an invalid {action} result"
            )
        if value.status != "passed":
            raise SelfBuildGuardianError(f"runtime controller {action} failed")
        return value

    def _apply_migrations(
        self,
        request: SelfBuildPromotionRequest,
        journal: dict[str, Any],
        observed_at_ns: int,
    ) -> None:
        if not request.migrations:
            return
        if self.migration_executor is None:
            raise SelfBuildGuardianRejected("migration executor is unavailable")
        journal["phase"] = "migrating"
        self._write(journal)
        for index, migration in enumerate(request.migrations):
            receipt = journal["migration_results"][index]
            if receipt["status"] == "applied":
                continue
            receipt["status"] = "applying"
            self._write(journal)
            evidence = self.migration_executor.apply(
                migration,
                self.release_driver.active_root,
                command_id=f"{request.promotion_id}/migration/{migration.migration_id}/apply",
                observed_at_ns=observed_at_ns + index,
            )
            receipt["apply_evidence_sha256"] = _sha256(
                evidence, "migration apply evidence"
            )
            receipt["status"] = "applied"
            self._write(journal)

    def _rollback_migrations(
        self,
        request: SelfBuildPromotionRequest,
        journal: dict[str, Any],
        observed_at_ns: int,
    ) -> None:
        actionable = {
            item["migration_id"]: item
            for item in journal.get("migration_results", [])
            if item.get("status") in {"applying", "applied"}
        }
        if not actionable:
            return
        if self.migration_executor is None:
            raise SelfBuildGuardianRecoveryRequired(
                "applied migrations cannot be rolled back without their executor"
            )
        by_id = {item.migration_id: item for item in request.migrations}
        for index, migration_id in enumerate(reversed(tuple(actionable))):
            migration = by_id[migration_id]
            receipt = actionable[migration_id]
            evidence = self.migration_executor.rollback(
                migration,
                self.release_driver.active_root,
                command_id=f"{request.promotion_id}/migration/{migration_id}/rollback",
                observed_at_ns=observed_at_ns + index,
            )
            receipt["rollback_evidence_sha256"] = _sha256(
                evidence, "migration rollback evidence"
            )
            receipt["status"] = "rolled_back"
            self._write(journal)

    def _rollback(
        self,
        request: SelfBuildPromotionRequest,
        journal: dict[str, Any],
        error: BaseException,
    ) -> None:
        failed_phase = journal["phase"]
        journal["phase"] = "rolling_back"
        journal["error_type"] = type(error).__name__
        self._write(journal)
        try:
            if failed_phase in {
                "activating",
                "active",
                "migrating",
                "starting",
                "health_checked",
                "resuming",
                "completed",
            }:
                stopped = self.runtime_controller.stop_failed(
                    request.promotion_id,
                    request.build.build_id,
                    observed_at_ns=max(time.time_ns(), request.requested_at_ns),
                )
                journal["runtime_results"].append(
                    self._require_passed_runtime_result(
                        stopped, "failed-candidate stop"
                    ).as_dict()
                )
                self._write(journal)
            self._rollback_migrations(
                request,
                journal,
                max(time.time_ns(), request.requested_at_ns),
            )
            journal["driver_receipt"] = self.release_driver.rollback(
                journal["driver_receipt"]
            )
            if journal["driver_receipt"].get("prior_present"):
                prior_build_id = journal["driver_receipt"].get("prior_build_id")
                if not isinstance(prior_build_id, str):
                    raise SelfBuildGuardianRecoveryRequired(
                        "prior release exists without an exact build identity"
                    )
                restarted = self.runtime_controller.start_rollback(
                    request.promotion_id,
                    prior_build_id,
                    self.release_driver.active_root,
                    observed_at_ns=max(time.time_ns(), request.requested_at_ns),
                )
                journal["runtime_results"].append(
                    self._require_passed_runtime_result(
                        restarted, "rollback start"
                    ).as_dict()
                )
            journal["phase"] = "rolled_back"
            self._write(journal)
        except Exception as rollback_error:
            journal["phase"] = "recovery_required"
            journal["rollback_error_type"] = type(rollback_error).__name__
            self._write(journal)
            raise SelfBuildGuardianRecoveryRequired(
                "promotion failed and automatic rollback was incomplete"
            ) from rollback_error

    def _health(self, request: SelfBuildPromotionRequest, observed_at_ns: int):
        results = []
        if set(request.health_probe_ids) != set(self.health_probes):
            raise SelfBuildGuardianRejected(
                "requested health probes differ from guardian configuration"
            )
        for probe_id in request.health_probe_ids:
            result = self.health_probes[probe_id].check(
                self.release_driver.active_root,
                observed_at_ns=observed_at_ns,
            )
            results.append(result)
        if any(item.status != "passed" for item in results):
            raise SelfBuildGuardianError("post-activation health check failed")
        return tuple(results)

    def promote(
        self,
        request: SelfBuildPromotionRequest,
        *,
        observed_at_ns: int,
    ) -> dict[str, Any]:
        if not isinstance(request, SelfBuildPromotionRequest):
            raise TypeError("request must be a SelfBuildPromotionRequest")
        _positive(observed_at_ns, "observed_at_ns")
        self._emit(
            level="INFO",
            event_type="self_build.promotion.requested",
            message="Received a sealed candidate promotion request.",
            promotion_id=request.promotion_id,
            details={
                "request_sha256": request.sha256(),
                "build_id": request.build.build_id,
                "operation_id": request.operation_id,
            },
            outcome="received",
            durable=True,
        )
        try:
            self._validate_request(request)
        except Exception as error:
            self._emit(
                level="ERROR",
                event_type="self_build.promotion.rejected",
                message="Rejected a candidate before trusted-build activation.",
                promotion_id=request.promotion_id,
                details={"error": error},
                outcome="rejected",
                durable=True,
            )
            raise
        with self._lock():
            path = self._path(request.promotion_id)
            if path.exists():
                existing = self._load(request.promotion_id)
                if existing.get("request_sha256") != request.sha256():
                    raise SelfBuildGuardianRejected(
                        "promotion_id already belongs to another request"
                    )
                if existing.get("phase") == "completed":
                    return existing
                raise SelfBuildGuardianRecoveryRequired(
                    "promotion has an incomplete journal; recover it first"
                )
            active = self.release_driver.active_build_id()
            if active != request.expected_active_build_id:
                raise SelfBuildGuardianRejected("active build changed after review")
            receipt = self.release_driver.prepare(request)
            journal = {
                "schema_version": SELF_BUILD_SCHEMA_VERSION,
                "promotion_id": request.promotion_id,
                "request_sha256": request.sha256(),
                "request": request.as_dict(),
                "phase": "prepared",
                "driver_receipt": receipt,
                "health_results": [],
                "runtime_results": [],
                "migration_results": [
                    {
                        "migration_id": item.migration_id,
                        "status": "pending",
                        "apply_evidence_sha256": None,
                        "rollback_evidence_sha256": None,
                    }
                    for item in request.migrations
                ],
                "resume_receipt_sha256": None,
                "error_type": None,
                "rollback_error_type": None,
                "observed_at_ns": observed_at_ns,
            }
            self._write(journal)
            try:
                journal["phase"] = "stopping"
                self._write(journal)
                stopped = self.runtime_controller.stop_active(
                    request.promotion_id,
                    request.expected_active_build_id,
                    observed_at_ns=observed_at_ns + 1,
                )
                journal["runtime_results"].append(
                    self._require_passed_runtime_result(
                        stopped, "active-runtime stop"
                    ).as_dict()
                )
                self._write(journal)
                journal["phase"] = "activating"
                self._write(journal)
                journal["driver_receipt"] = self.release_driver.activate(receipt)
                journal["phase"] = "active"
                self._write(journal)
                self._apply_migrations(request, journal, observed_at_ns + 2)
                journal["phase"] = "starting"
                self._write(journal)
                started = self.runtime_controller.start_active(
                    request.promotion_id,
                    request.build.build_id,
                    self.release_driver.active_root,
                    observed_at_ns=observed_at_ns + 3,
                )
                journal["runtime_results"].append(
                    self._require_passed_runtime_result(
                        started, "candidate-runtime start"
                    ).as_dict()
                )
                self._write(journal)
                results = self._health(request, observed_at_ns + 4)
                journal["health_results"] = [item.as_dict() for item in results]
                journal["phase"] = "health_checked"
                self._write(journal)
                journal["phase"] = "resuming"
                self._write(journal)
                resume_receipt = self.operation_resumer.resume(
                    request.operation_id,
                    request.checkpoint_id,
                    request.promotion_id,
                )
                journal["resume_receipt_sha256"] = _sha256(
                    resume_receipt, "resume_receipt_sha256"
                )
                self.release_driver.cleanup(journal["driver_receipt"])
                journal["phase"] = "completed"
                return self._write(journal)
            except Exception as error:
                self._rollback(request, journal, error)
                raise SelfBuildGuardianError(
                    "promotion failed and the prior build was restored"
                ) from error

    def recover(self, request: SelfBuildPromotionRequest) -> dict[str, Any]:
        if not isinstance(request, SelfBuildPromotionRequest):
            raise TypeError("request must be a SelfBuildPromotionRequest")
        with self._lock():
            journal = self._load(request.promotion_id)
            if journal.get("request_sha256") != request.sha256():
                raise SelfBuildGuardianRejected("recovery request hash mismatch")
            phase = journal.get("phase")
            if phase in ("completed", "rolled_back"):
                return journal
            if phase == "recovery_required":
                raise SelfBuildGuardianRecoveryRequired(
                    "promotion requires operator recovery"
                )
            if phase in ("health_checked", "resuming"):
                try:
                    results = self._health(request, int(journal["observed_at_ns"]) + 2)
                    journal["health_results"] = [item.as_dict() for item in results]
                    journal["phase"] = "resuming"
                    self._write(journal)
                    receipt = self.operation_resumer.resume(
                        request.operation_id,
                        request.checkpoint_id,
                        request.promotion_id,
                    )
                    journal["resume_receipt_sha256"] = _sha256(
                        receipt, "resume_receipt_sha256"
                    )
                    self.release_driver.cleanup(journal["driver_receipt"])
                    journal["phase"] = "completed"
                    return self._write(journal)
                except Exception as error:
                    self._rollback(request, journal, error)
                    raise SelfBuildGuardianError(
                        "promotion recovery failed and restored the prior build"
                    ) from error
            error = SelfBuildGuardianError(
                "promotion interrupted before verified health"
            )
            self._rollback(request, journal, error)
            return journal


__all__ = [
    "GUARDIAN_CHECK_STATUSES",
    "GUARDIAN_PHASES",
    "MAX_GUARDIAN_CHECKS",
    "MAX_GUARDIAN_JOURNAL_BYTES",
    "DurableOperationResumer",
    "FileHashHealthProbe",
    "GuardianHealthProbe",
    "GuardianMigrationExecutor",
    "GuardianOperationResumer",
    "GuardianRuntimeController",
    "ManagedReleaseDriver",
    "SelfBuildCheckResult",
    "SelfBuildGuardianError",
    "SelfBuildGuardianRecoveryRequired",
    "SelfBuildGuardianRejected",
    "SelfBuildMigration",
    "SelfBuildPromotionGuardian",
    "SelfBuildPromotionRequest",
]
