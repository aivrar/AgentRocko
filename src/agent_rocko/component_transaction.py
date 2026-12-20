"""Transactional execution for reviewed Agent Rocko component plans.

The executor has no generic shell-command driver.  It binds a deterministic
planner result to the current catalog and state revision, stages through an
explicit driver, verifies before and after commit, atomically commits installed
state once, and retains a bounded recovery journal around filesystem mutation.
"""

from __future__ import annotations

import errno
import hashlib
import json
import os
import re
import shutil
import stat
import tempfile
import threading
import uuid
from contextlib import contextmanager, nullcontext
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator, Mapping, Protocol, Sequence

from .bounded_json import BoundedJsonError, loads_bounded_json, read_bounded_bytes
from .operation_debug_log import OperationDebugLog
from .optional_components import (
    OptionalComponentPlanner,
    OptionalComponentStateAuthority,
)


COMPONENT_TRANSACTION_SCHEMA_VERSION = "1.0.0"
MAX_COMPONENT_TRANSACTION_BYTES = 2 * 1024 * 1024
MAX_COMPONENT_TRANSACTIONS = 64
MAX_MANAGED_TREE_FILES = 4096
# Qualified CUDA dependency closures can exceed 1 GiB (Buun: 1.11 GiB).
# Tree hashing/extraction streams files; retain a finite 2 GiB bound.
MAX_MANAGED_TREE_BYTES = 2 * 1024 * 1024 * 1024

_OPERATION_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$")
_PLAN_DIGEST = re.compile(r"^sha256:[0-9a-f]{64}$")
_PHASES = frozenset(
    {
        "preparing",
        "prepared",
        "committing",
        "committed",
        "state_committed",
        "rolling_back",
        "rolled_back",
        "recovery_required",
        "completed",
    }
)
_STEP_STATUSES = frozenset(
    {"planned", "initialized", "prepared", "committed", "verified", "rolled_back", "cleaned"}
)
_TERMINAL_PHASES = frozenset({"rolled_back", "completed"})
_JOURNAL_FIELDS = frozenset(
    {
        "schema_version",
        "transaction_id",
        "operation_id",
        "plan_digest",
        "catalog_fingerprint",
        "state_revision",
        "phase",
        "created_at",
        "updated_at",
        "steps",
        "error",
        "recovery_outcome",
    }
)
_STEP_FIELDS = frozenset(
    {
        "sequence",
        "category",
        "id",
        "driver_key",
        "action",
        "target",
        "shared_dependency_groups",
        "status",
        "receipt",
    }
)
_TARGET_FIELDS = frozenset({"version", "ref"})
_INLINE_SECRET = re.compile(
    r"(?i)\b(api[-_]?key|token|password|secret|authorization)\s*([:=])\s*([^\s,;]+)"
)
_AUTH_SECRET = re.compile(r"(?i)\b(Bearer|Basic)\s+[A-Za-z0-9._~+/=-]+")


class ComponentTransactionError(RuntimeError):
    """A component transaction failed safely or needs recovery."""


class ComponentExecutionLockBusy(BlockingIOError):
    """The actual nonblocking OS lock was held by another execution."""


class ComponentPlanRejectedError(ComponentTransactionError):
    """The reviewed plan no longer matches executable authority state."""


class ComponentDriverError(ComponentTransactionError):
    """An explicit component installation driver failed its contract."""


class ComponentRecoveryRequiredError(ComponentTransactionError):
    """Rollback or post-commit cleanup requires a later recovery pass."""


class ComponentInstallDriver(Protocol):
    """Restart-recoverable driver contract for one explicit install boundary."""

    driver_key: str

    def initialize(
        self,
        *,
        transaction_id: str,
        step: Mapping[str, Any],
    ) -> dict[str, Any]: ...

    def prepare(self, receipt: Mapping[str, Any]) -> dict[str, Any]: ...

    def verify_prepared(self, receipt: Mapping[str, Any]) -> None: ...

    def commit(self, receipt: Mapping[str, Any]) -> dict[str, Any]: ...

    def verify_committed(self, receipt: Mapping[str, Any]) -> None: ...

    def rollback(self, receipt: Mapping[str, Any]) -> dict[str, Any]: ...

    def cleanup(self, receipt: Mapping[str, Any]) -> dict[str, Any]: ...


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _redacted_error(error: BaseException) -> str:
    value = f"{type(error).__name__}: {error}"
    value = _INLINE_SECRET.sub(
        lambda match: f"{match.group(1)}{match.group(2)}[REDACTED]", value
    )
    value = _AUTH_SECRET.sub(lambda match: f"{match.group(1)} [REDACTED]", value)
    return value[:2048]


def _bounded_json_bytes(value: Mapping[str, Any]) -> bytes:
    try:
        raw = json.dumps(
            value,
            ensure_ascii=False,
            allow_nan=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
    except (RecursionError, TypeError, ValueError) as error:
        raise ComponentTransactionError("transaction data must be JSON") from error
    if len(raw) > MAX_COMPONENT_TRANSACTION_BYTES:
        raise ComponentTransactionError("transaction data exceeds the persistence limit")
    return raw


def _fsync_directory(path: Path) -> None:
    if os.name == "nt":
        return
    descriptor = os.open(path, os.O_RDONLY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def _is_safe_operation_id(value: Any) -> bool:
    return isinstance(value, str) and _OPERATION_ID.fullmatch(value) is not None


def _validate_receipt(value: Any, path: str) -> dict[str, Any] | None:
    if value is None:
        return None
    if not isinstance(value, dict):
        raise ComponentTransactionError(f"{path} must be an object or null")
    _bounded_json_bytes(value)
    return json.loads(json.dumps(value, ensure_ascii=False, allow_nan=False))


def validate_component_transaction(value: Any) -> dict[str, Any]:
    """Validate and detach one restart-recovery journal."""

    if not isinstance(value, dict) or set(value) != _JOURNAL_FIELDS:
        raise ComponentTransactionError("transaction journal has incorrect fields")
    if value["schema_version"] != COMPONENT_TRANSACTION_SCHEMA_VERSION:
        raise ComponentTransactionError("transaction schema_version is unsupported")
    if not isinstance(value["transaction_id"], str) or not re.fullmatch(
        r"tx-[0-9a-f]{32}", value["transaction_id"]
    ):
        raise ComponentTransactionError("transaction_id is invalid")
    if not _is_safe_operation_id(value["operation_id"]):
        raise ComponentTransactionError("operation_id is invalid")
    if not isinstance(value["plan_digest"], str) or _PLAN_DIGEST.fullmatch(
        value["plan_digest"]
    ) is None:
        raise ComponentTransactionError("plan_digest is invalid")
    fingerprint = value["catalog_fingerprint"]
    if not isinstance(fingerprint, str) or re.fullmatch(r"[0-9a-f]{64}", fingerprint) is None:
        raise ComponentTransactionError("catalog_fingerprint is invalid")
    revision = value["state_revision"]
    if isinstance(revision, bool) or not isinstance(revision, int) or revision < 0:
        raise ComponentTransactionError("state_revision is invalid")
    if value["phase"] not in _PHASES:
        raise ComponentTransactionError("transaction phase is invalid")
    for field in ("created_at", "updated_at"):
        if not isinstance(value[field], str) or not value[field]:
            raise ComponentTransactionError(f"transaction {field} is invalid")
    for field in ("error", "recovery_outcome"):
        if value[field] is not None and (
            not isinstance(value[field], str)
            or not value[field]
            or len(value[field]) > 2048
        ):
            raise ComponentTransactionError(f"transaction {field} is invalid")
    steps = value["steps"]
    if not isinstance(steps, list) or not steps or len(steps) > 640:
        raise ComponentTransactionError("transaction steps must be a bounded array")
    seen: set[tuple[str, str]] = set()
    for index, raw_step in enumerate(steps):
        path = f"transaction.steps[{index}]"
        if not isinstance(raw_step, dict) or set(raw_step) != _STEP_FIELDS:
            raise ComponentTransactionError(f"{path} has incorrect fields")
        if raw_step["sequence"] != index:
            raise ComponentTransactionError(f"{path}.sequence is invalid")
        if raw_step["category"] not in {"component", "dependency_group"}:
            raise ComponentTransactionError(f"{path}.category is invalid")
        if not isinstance(raw_step["id"], str) or not raw_step["id"]:
            raise ComponentTransactionError(f"{path}.id is invalid")
        identity = (raw_step["category"], raw_step["id"])
        if identity in seen:
            raise ComponentTransactionError(f"{path} duplicates a step")
        seen.add(identity)
        if not isinstance(raw_step["driver_key"], str) or not raw_step["driver_key"]:
            raise ComponentTransactionError(f"{path}.driver_key is invalid")
        if raw_step["action"] not in {"install", "update"}:
            raise ComponentTransactionError(f"{path}.action is invalid")
        target = raw_step["target"]
        if not isinstance(target, dict) or set(target) != _TARGET_FIELDS:
            raise ComponentTransactionError(f"{path}.target is invalid")
        if target["version"] is None and target["ref"] is None:
            raise ComponentTransactionError(f"{path}.target has no exact identity")
        for field in ("version", "ref"):
            if target[field] is not None and (
                not isinstance(target[field], str) or not target[field]
            ):
                raise ComponentTransactionError(f"{path}.target.{field} is invalid")
        groups = raw_step["shared_dependency_groups"]
        if not isinstance(groups, list) or any(not isinstance(item, str) for item in groups):
            raise ComponentTransactionError(
                f"{path}.shared_dependency_groups is invalid"
            )
        if len(groups) != len(set(groups)):
            raise ComponentTransactionError(
                f"{path}.shared_dependency_groups contains duplicates"
            )
        if raw_step["status"] not in _STEP_STATUSES:
            raise ComponentTransactionError(f"{path}.status is invalid")
        _validate_receipt(raw_step["receipt"], f"{path}.receipt")
    return json.loads(json.dumps(value, ensure_ascii=False, allow_nan=False))


class ComponentTransactionJournalStore:
    """Bounded atomic journal storage under the AR component state root."""

    def __init__(self, state_root: str | Path) -> None:
        self.root = Path(state_root).resolve(strict=False) / "components" / "transactions"
        self._lock = threading.RLock()

    def _ensure_root(self) -> None:
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        mode = self.root.lstat().st_mode
        if stat.S_ISLNK(mode) or not stat.S_ISDIR(mode):
            raise ComponentTransactionError("transaction root must be a real directory")

    def _path(self, transaction_id: str) -> Path:
        if not isinstance(transaction_id, str) or re.fullmatch(
            r"tx-[0-9a-f]{32}", transaction_id
        ) is None:
            raise ComponentTransactionError("transaction_id is invalid")
        return self.root / f"{transaction_id}.json"

    def write(self, journal: Mapping[str, Any]) -> dict[str, Any]:
        value = validate_component_transaction(journal)
        value["updated_at"] = _utc_now()
        raw = _bounded_json_bytes(validate_component_transaction(value))
        with self._lock:
            self._ensure_root()
            path = self._path(value["transaction_id"])
            if path.exists() and path.is_symlink():
                raise ComponentTransactionError("transaction journal cannot be a symlink")
            descriptor, temporary_name = tempfile.mkstemp(
                prefix=f".{value['transaction_id']}.", suffix=".tmp", dir=self.root
            )
            temporary = Path(temporary_name)
            try:
                with os.fdopen(descriptor, "wb") as stream:
                    stream.write(raw)
                    stream.flush()
                    os.fsync(stream.fileno())
                if os.name != "nt":
                    temporary.chmod(stat.S_IRUSR | stat.S_IWUSR)
                os.replace(temporary, path)
                _fsync_directory(self.root)
            finally:
                try:
                    temporary.unlink()
                except FileNotFoundError:
                    pass
        return value

    def load(self, transaction_id: str) -> dict[str, Any]:
        path = self._path(transaction_id)
        if path.is_symlink() or not path.is_file():
            raise ComponentTransactionError("transaction journal must be a regular file")
        raw = read_bounded_bytes(path, max_bytes=MAX_COMPONENT_TRANSACTION_BYTES)
        try:
            value = loads_bounded_json(raw, max_bytes=MAX_COMPONENT_TRANSACTION_BYTES)
        except (BoundedJsonError, UnicodeError, json.JSONDecodeError) as error:
            raise ComponentTransactionError("transaction journal is invalid JSON") from error
        return validate_component_transaction(value)

    def list(self) -> list[dict[str, Any]]:
        with self._lock:
            try:
                mode = self.root.lstat().st_mode
            except FileNotFoundError:
                return []
            if stat.S_ISLNK(mode) or not stat.S_ISDIR(mode):
                raise ComponentTransactionError("transaction root must be a real directory")
            paths = sorted(self.root.glob("tx-*.json"))
            if len(paths) > MAX_COMPONENT_TRANSACTIONS * 4:
                raise ComponentTransactionError("transaction journal count exceeds safety limit")
            return [self.load(path.stem) for path in paths]

    def prune_terminal(self) -> None:
        journals = self.list()
        terminal = [item for item in journals if item["phase"] in _TERMINAL_PHASES]
        terminal.sort(key=lambda item: (item["updated_at"], item["transaction_id"]))
        for journal in terminal[:-MAX_COMPONENT_TRANSACTIONS]:
            path = self._path(journal["transaction_id"])
            if path.is_file() and not path.is_symlink():
                path.unlink()
        if self.root.exists():
            _fsync_directory(self.root)


def _real_directory(path: Path, label: str) -> None:
    if not path.exists() or path.is_symlink() or not path.is_dir():
        raise ComponentDriverError(f"{label} must be a real directory")


def _inside(path: Path, root: Path, label: str) -> Path:
    resolved = path.resolve(strict=False)
    resolved_root = root.resolve(strict=False)
    if resolved == resolved_root or resolved_root not in resolved.parents:
        raise ComponentDriverError(f"{label} escaped its managed root")
    return resolved


def remove_managed_directory(path: Path, root: Path) -> None:
    # W19.5 review P1-6: inspect the un-resolved entry BEFORE resolving so a symlink or Windows junction to a
    # sibling directory under `root` is rejected instead of followed and deleted.
    try:
        meta = path.lstat()
    except FileNotFoundError:
        return
    if (
        stat.S_ISLNK(meta.st_mode)
        or bool(getattr(meta, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400))
        or not stat.S_ISDIR(meta.st_mode)
    ):
        raise ComponentDriverError("managed delete target must be a real directory")
    resolved = _inside(path, root, "managed delete target")
    resolved_parent = path.parent.resolve(strict=True)
    if resolved != resolved_parent / path.name:
        raise ComponentDriverError("managed delete target must be a real directory")
    shutil.rmtree(path)


def _tree_manifest(path: Path, *, maximum_bytes: int = MAX_MANAGED_TREE_BYTES) -> tuple[list[dict[str, Any]], int]:
    _real_directory(path, "managed tree")
    rows: list[dict[str, Any]] = []
    total = 0
    for root_name, directory_names, file_names in os.walk(path, followlinks=False):
        root = Path(root_name)
        for name in directory_names:
            candidate = root / name
            if candidate.is_symlink():
                raise ComponentDriverError("managed tree cannot contain symlinks")
        for name in file_names:
            candidate = root / name
            mode = candidate.lstat().st_mode
            if stat.S_ISLNK(mode) or not stat.S_ISREG(mode):
                raise ComponentDriverError("managed tree can contain only regular files")
            relative = candidate.relative_to(path).as_posix()
            size = candidate.stat().st_size
            total += size
            if total > maximum_bytes:
                raise ComponentDriverError("managed tree exceeds the byte limit")
            digest = hashlib.sha256()
            with candidate.open("rb") as stream:
                while chunk := stream.read(1024 * 1024):
                    digest.update(chunk)
            rows.append({"path": relative, "size": size, "sha256": digest.hexdigest()})
            if len(rows) > MAX_MANAGED_TREE_FILES:
                raise ComponentDriverError("managed tree exceeds the file limit")
    rows.sort(key=lambda row: row["path"])
    return rows, total


@contextmanager
def component_execution_lock(component_state_root: str | Path, *, blocking: bool = True,
                             shared: bool = False, create: bool = True) -> Iterator[None]:
    """Serialize install, update, release, and recovery for one state authority.

    create=False (Source350a): the folder must already exist; a missing one raises FileNotFoundError instead of
    being made with its parents."""

    if type(blocking) is not bool:
        raise TypeError("blocking must be boolean")
    if type(shared) is not bool:
        raise TypeError("shared must be boolean")
    if type(create) is not bool:
        raise TypeError("create must be boolean")
    root = Path(component_state_root).resolve(strict=False)
    if root.exists() and (root.is_symlink() or not root.is_dir()):
        raise ComponentTransactionError(
            "component state root must be a real directory"
        )
    if create:
        root.mkdir(parents=True, exist_ok=True, mode=0o700)
    lock_path = root / "install-execution.lock"
    if lock_path.exists() or lock_path.is_symlink():
        mode = lock_path.lstat().st_mode
        if stat.S_ISLNK(mode) or not stat.S_ISREG(mode):
            raise ComponentTransactionError("execution lock must be a regular file")
    descriptor = os.open(lock_path, os.O_CREAT | os.O_RDWR, 0o600)
    try:
        if os.name == "nt":
            import msvcrt

            if os.fstat(descriptor).st_size == 0:
                os.write(descriptor, b"\0")
            os.lseek(descriptor, 0, os.SEEK_SET)
            def claim():
                msvcrt.locking(descriptor, msvcrt.LK_LOCK if blocking else msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            def claim():
                mode = fcntl.LOCK_SH if shared else fcntl.LOCK_EX
                fcntl.flock(descriptor, mode | (0 if blocking else fcntl.LOCK_NB))
        try:
            claim()
        except OSError as error:
            if not blocking and error.errno in {errno.EACCES, errno.EAGAIN, errno.EDEADLK}:
                raise ComponentExecutionLockBusy("Component execution lock is busy") from error
            raise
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


class ManagedTreeInstallDriver:
    """No-command driver for bounded, pre-reviewed AR-owned file trees."""

    _tree_bytes_limit = MAX_MANAGED_TREE_BYTES

    def __init__(
        self,
        *,
        driver_key: str,
        install_root: str | Path,
        sources: Mapping[str, str | Path],
    ) -> None:
        if not isinstance(driver_key, str) or not driver_key:
            raise ValueError("driver_key must be non-empty")
        self.driver_key = driver_key
        self.install_root = Path(install_root).resolve(strict=False)
        self.sources = {
            component_id: Path(source).resolve(strict=False)
            for component_id, source in sources.items()
        }
        self.transaction_root = self.install_root / ".component-transactions"

    def initialize(
        self,
        *,
        transaction_id: str,
        step: Mapping[str, Any],
    ) -> dict[str, Any]:
        component_id = str(step["id"])
        source = self.sources.get(component_id)
        if source is None:
            raise ComponentDriverError(
                f"driver {self.driver_key!r} has no reviewed source for {component_id!r}"
            )
        _real_directory(source, "component source")
        category = "components" if step["category"] == "component" else "dependency-groups"
        step_root = self.transaction_root / transaction_id / category / component_id
        target = self.install_root / category / component_id
        stage = step_root / "stage"
        backup = step_root / "backup"
        for candidate, label in (
            (step_root, "transaction step"),
            (target, "component target"),
            (stage, "component stage"),
            (backup, "component backup"),
        ):
            _inside(candidate, self.install_root, label)
        if target.is_symlink():
            raise ComponentDriverError("component target cannot be a symlink")
        if target.exists() and not target.is_dir():
            raise ComponentDriverError("component target must be a directory")
        return {
            "driver_key": self.driver_key,
            "transaction_id": transaction_id,
            "category": step["category"],
            "id": component_id,
            "source_path": str(source),
            "step_root": str(step_root),
            "stage_path": str(stage),
            "target_path": str(target),
            "backup_path": str(backup),
            "manifest": [],
            "total_bytes": 0,
            "initial_target_present": target.exists(),
            "had_previous": False,
            "status": "initialized",
        }

    def _paths(self, receipt: Mapping[str, Any]) -> tuple[Path, Path, Path, Path, Path]:
        if receipt.get("driver_key") != self.driver_key:
            raise ComponentDriverError("receipt belongs to another driver")
        component_id = str(receipt.get("id", ""))
        transaction_id = str(receipt.get("transaction_id", ""))
        category_value = receipt.get("category")
        if re.fullmatch(r"tx-[0-9a-f]{32}", transaction_id) is None:
            raise ComponentDriverError("receipt transaction_id is invalid")
        if category_value not in {"component", "dependency_group"}:
            raise ComponentDriverError("receipt category is invalid")
        configured_source = self.sources.get(component_id)
        if configured_source is None:
            raise ComponentDriverError("receipt component has no reviewed source")
        source = Path(str(receipt["source_path"])).resolve(strict=False)
        if source != configured_source:
            raise ComponentDriverError("receipt source differs from reviewed source")
        category = "components" if category_value == "component" else "dependency-groups"
        expected_step_root = (
            self.transaction_root / transaction_id / category / component_id
        ).resolve(strict=False)
        expected_target = (self.install_root / category / component_id).resolve(
            strict=False
        )
        step_root = _inside(
            Path(str(receipt["step_root"])), self.install_root, "transaction step"
        )
        stage = _inside(Path(str(receipt["stage_path"])), self.install_root, "component stage")
        target = _inside(
            Path(str(receipt["target_path"])), self.install_root, "component target"
        )
        backup = _inside(
            Path(str(receipt["backup_path"])), self.install_root, "component backup"
        )
        if step_root != expected_step_root:
            raise ComponentDriverError("receipt transaction path is not canonical")
        if target != expected_target:
            raise ComponentDriverError("receipt target path is not canonical")
        if stage != step_root / "stage" or backup != step_root / "backup":
            raise ComponentDriverError("receipt staging paths are not canonical")
        return source, step_root, stage, target, backup

    def prepare(self, receipt: Mapping[str, Any]) -> dict[str, Any]:
        from .native_component_usage import native_component_mutation_guard

        self._paths(receipt)
        guard = (native_component_mutation_guard(self.install_root, str(receipt["id"]),
                                                transaction_id=str(receipt["transaction_id"]))
                 if receipt["category"] == "component" else nullcontext())
        with guard:
            return self._prepare(receipt)

    def _prepare(self, receipt: Mapping[str, Any]) -> dict[str, Any]:
        value = dict(receipt)
        source, step_root, stage, _target, backup = self._paths(value)
        _real_directory(source, "component source")
        source_manifest, source_total = _tree_manifest(source, maximum_bytes=self._tree_bytes_limit)
        if stage.exists() or stage.is_symlink() or backup.exists() or backup.is_symlink():
            raise ComponentDriverError("component staging paths are not empty")
        step_root.mkdir(parents=True, exist_ok=True, mode=0o700)
        # Staging is the existing durable writer intent. Keep it discoverable
        # before any target rename, through state commit and recovery/cleanup.
        for directory in (step_root, step_root.parent, step_root.parent.parent,
                          self.transaction_root, self.install_root):
            _fsync_directory(directory)
        shutil.copytree(source, stage)
        manifest, total = _tree_manifest(stage, maximum_bytes=self._tree_bytes_limit)
        if manifest != source_manifest or total != source_total:
            raise ComponentDriverError("staged component differs from reviewed source")
        value["manifest"] = manifest
        value["total_bytes"] = total
        value["status"] = "prepared"
        return value

    def verify_prepared(self, receipt: Mapping[str, Any]) -> None:
        _source, _step_root, stage, _target, _backup = self._paths(receipt)
        manifest, total = _tree_manifest(stage, maximum_bytes=self._tree_bytes_limit)
        if manifest != receipt.get("manifest") or total != receipt.get("total_bytes"):
            raise ComponentDriverError("prepared component manifest changed")

    def commit(self, receipt: Mapping[str, Any]) -> dict[str, Any]:
        from .native_component_usage import native_component_mutation_guard

        self._paths(receipt)
        guard = (native_component_mutation_guard(self.install_root, str(receipt["id"]),
                                                transaction_id=str(receipt["transaction_id"]))
                 if receipt["category"] == "component" else nullcontext())
        with guard:
            return self._commit(receipt)

    def _commit(self, receipt: Mapping[str, Any]) -> dict[str, Any]:
        value = dict(receipt)
        _source, _step_root, stage, target, backup = self._paths(value)
        self.verify_prepared(value)
        target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        if backup.exists() or backup.is_symlink():
            raise ComponentDriverError("component backup already exists")
        had_previous = target.exists()
        if had_previous is not bool(value.get("initial_target_present")):
            raise ComponentDriverError("component target changed after plan preparation")
        if had_previous:
            if target.is_symlink() or not target.is_dir():
                raise ComponentDriverError("existing component target must be a real directory")
            os.replace(target, backup)
        try:
            os.replace(stage, target)
        except BaseException:
            if backup.exists() and not target.exists():
                os.replace(backup, target)
            raise
        _fsync_directory(target.parent)
        value["had_previous"] = had_previous
        value["status"] = "committed"
        return value

    def verify_committed(self, receipt: Mapping[str, Any]) -> None:
        _source, _step_root, _stage, target, _backup = self._paths(receipt)
        manifest, total = _tree_manifest(target, maximum_bytes=self._tree_bytes_limit)
        if manifest != receipt.get("manifest") or total != receipt.get("total_bytes"):
            raise ComponentDriverError("committed component manifest changed")

    def rollback(self, receipt: Mapping[str, Any]) -> dict[str, Any]:
        from .native_component_usage import native_component_mutation_guard

        _source, _step_root, stage, target, backup = self._paths(receipt)
        changes_target = (backup.exists() or backup.is_symlink() or
                          (target.exists() and not stage.exists()
                           and not bool(receipt.get("initial_target_present"))))
        guard = (native_component_mutation_guard(self.install_root, str(receipt["id"]),
                                                transaction_id=str(receipt["transaction_id"]))
                 if changes_target and receipt["category"] == "component" else nullcontext())
        with guard:
            return self._rollback(receipt)

    def _rollback(self, receipt: Mapping[str, Any]) -> dict[str, Any]:
        value = dict(receipt)
        _source, _step_root, stage, target, backup = self._paths(value)
        if backup.exists() or backup.is_symlink():
            if backup.is_symlink() or not backup.is_dir():
                raise ComponentDriverError("component backup must be a real directory")
            if target.exists():
                remove_managed_directory(target, self.install_root)
            os.replace(backup, target)
            _fsync_directory(target.parent)
        elif (
            target.exists()
            and not stage.exists()
            and not bool(value.get("initial_target_present"))
        ):
            remove_managed_directory(target, self.install_root)
            _fsync_directory(target.parent)
        if stage.exists() or stage.is_symlink():
            remove_managed_directory(stage, self.install_root)
        value["status"] = "rolled_back"
        return value

    def cleanup(self, receipt: Mapping[str, Any]) -> dict[str, Any]:
        value = dict(receipt)
        _source, step_root, stage, _target, backup = self._paths(value)
        for candidate in (stage, backup):
            if candidate.exists() or candidate.is_symlink():
                remove_managed_directory(candidate, self.install_root)
        if step_root.exists():
            remove_managed_directory(step_root, self.install_root)
        category_root = step_root.parent
        if category_root.exists() and category_root.is_dir() and not category_root.is_symlink():
            try:
                category_root.rmdir()
            except OSError:
                pass
        transaction = self.transaction_root / str(receipt["transaction_id"])
        if transaction.exists() and transaction.is_dir() and not transaction.is_symlink():
            try:
                transaction.rmdir()
            except OSError:
                pass
        value["status"] = "cleaned"
        return value


class ComponentTransactionExecutor:
    """Execute one reviewed plan with staging, rollback, and restart recovery."""

    def __init__(
        self,
        *,
        state_authority: OptionalComponentStateAuthority,
        operation_log: OperationDebugLog,
        drivers: Mapping[str, ComponentInstallDriver],
    ) -> None:
        if not isinstance(operation_log, OperationDebugLog):
            raise TypeError("operation_log is required")
        self.state_authority = state_authority
        self.operation_log = operation_log
        self.planner = OptionalComponentPlanner(
            state_authority.catalog, operation_log=operation_log
        )
        self.drivers = dict(drivers)
        for key, driver in self.drivers.items():
            if not isinstance(key, str) or not key or driver.driver_key != key:
                raise ValueError("driver registry keys must match driver_key")
        self.journals = ComponentTransactionJournalStore(state_authority.state_root)
        self._lock = threading.RLock()

    @contextmanager
    def _execution_lock(self) -> Iterator[None]:
        with component_execution_lock(self.state_authority.root):
            yield

    @staticmethod
    def _verified_plan_digest(plan: Mapping[str, Any]) -> str:
        if not isinstance(plan, Mapping):
            raise ComponentPlanRejectedError("reviewed plan must be an object")
        claimed = plan.get("plan_digest")
        if not isinstance(claimed, str) or _PLAN_DIGEST.fullmatch(claimed) is None:
            raise ComponentPlanRejectedError("reviewed plan has no valid digest")
        payload = {key: value for key, value in plan.items() if key != "plan_digest"}
        actual = "sha256:" + hashlib.sha256(_bounded_json_bytes(payload)).hexdigest()
        if actual != claimed:
            raise ComponentPlanRejectedError("reviewed plan digest does not match its content")
        return claimed

    def _driver_for(self, step: Mapping[str, Any]) -> tuple[str, ComponentInstallDriver]:
        exact = f"{step['category']}:{step['id']}"
        if exact in self.drivers:
            return exact, self.drivers[exact]
        if step["category"] == "component":
            fallback = f"component-method:{step['install_method']}"
        else:
            fallback = f"dependency-kind:{step['kind']}"
        if fallback not in self.drivers:
            raise ComponentPlanRejectedError(
                f"no reviewed install driver is registered for {step['id']!r}"
            )
        return fallback, self.drivers[fallback]

    def _steps(self, plan: Mapping[str, Any]) -> list[dict[str, Any]]:
        steps: list[dict[str, Any]] = []
        for category, rows in (
            ("dependency_group", plan["shared_dependency_groups"]),
            ("component", plan["components"]),
        ):
            for row in rows:
                if row["action"] not in {"install", "update"}:
                    continue
                raw = {
                    "category": category,
                    "id": row["id"],
                    "kind": row["kind"],
                    "install_method": row.get("install_method"),
                }
                driver_key, _driver = self._driver_for(raw)
                steps.append(
                    {
                        "sequence": len(steps),
                        "category": category,
                        "id": row["id"],
                        "driver_key": driver_key,
                        "action": row["action"],
                        "target": {
                            "version": row["target"]["version"],
                            "ref": row["target"]["ref"],
                        },
                        "shared_dependency_groups": list(
                            row.get("shared_dependency_groups", [])
                        ),
                        "status": "planned",
                        "receipt": None,
                    }
                )
        return steps

    def _new_journal(
        self,
        *,
        operation_id: str,
        plan: Mapping[str, Any],
        steps: Sequence[Mapping[str, Any]],
    ) -> dict[str, Any]:
        now = _utc_now()
        return validate_component_transaction(
            {
                "schema_version": COMPONENT_TRANSACTION_SCHEMA_VERSION,
                "transaction_id": f"tx-{uuid.uuid4().hex}",
                "operation_id": operation_id,
                "plan_digest": plan["plan_digest"],
                "catalog_fingerprint": plan["catalog_fingerprint"],
                "state_revision": plan["state_revision"],
                "phase": "preparing",
                "created_at": now,
                "updated_at": now,
                "steps": [dict(step) for step in steps],
                "error": None,
                "recovery_outcome": None,
            }
        )

    def _save(self, journal: dict[str, Any], *, phase: str | None = None) -> dict[str, Any]:
        if phase is not None:
            journal["phase"] = phase
        written = self.journals.write(journal)
        # Preserve nested step object identities while an execution loop holds
        # a step reference.  Replacing the whole journal here would leave that
        # reference detached and later receipt/status mutations unjournaled.
        journal["updated_at"] = written["updated_at"]
        return journal

    def _emit_step(
        self,
        journal: Mapping[str, Any],
        step: Mapping[str, Any],
        stage: str,
        *,
        outcome: str,
    ) -> None:
        self.operation_log.emit(
            level="INFO" if outcome == "succeeded" else "WARNING",
            event_type=f"components.transaction.step.{stage}",
            component="component-installer",
            message=f"Component transaction step {stage}",
            correlation={
                "operation_id": journal["operation_id"],
                "transaction_id": journal["transaction_id"],
                "component_id": step["id"],
            },
            details={
                "sequence": step["sequence"],
                "category": step["category"],
                "action": step["action"],
                "driver_key": step["driver_key"],
                "target": step["target"],
            },
            outcome=outcome,
            durable=True,
        )

    @contextmanager
    def _step_operation(
        self,
        journal: Mapping[str, Any],
        step: Mapping[str, Any],
        phase: str,
    ) -> Iterator[None]:
        with self.operation_log.operation(
            event_type=f"components.transaction.step.{phase}",
            component="component-installer",
            message=f"Component transaction step {phase}",
            correlation={
                "operation_id": journal["operation_id"],
                "transaction_id": journal["transaction_id"],
                "component_id": step["id"],
            },
            details={
                "sequence": step["sequence"],
                "category": step["category"],
                "action": step["action"],
                "driver_key": step["driver_key"],
                "target": step["target"],
            },
        ):
            yield

    def _receipt_driver(self, journal, step):
        driver = self.drivers.get(step["driver_key"])
        selector = getattr(driver, "for_receipt", None)
        if selector is not None and step["receipt"] is not None:
            return selector(step["receipt"], transaction_id=journal["transaction_id"],
                            operation_id=journal["operation_id"])
        return driver

    def _state_matches_committed_transaction(self, journal: Mapping[str, Any]) -> bool:
        state = self.state_authority.load()
        for step in journal["steps"]:
            collection = (
                "components"
                if step["category"] == "component"
                else "shared_dependency_groups"
            )
            entry = state[collection].get(step["id"])
            if entry is None or entry["status"] != "installed":
                return False
            if entry["installed_version"] != step["target"]["version"]:
                return False
            if entry["installed_ref"] != step["target"]["ref"]:
                return False
            if entry["last_operation_id"] != journal["operation_id"]:
                return False
            receipt = step["receipt"] or {}
            if ("installed_native_authority_sha256" in receipt
                    and entry.get("installed_native_authority_sha256") != receipt["installed_native_authority_sha256"]):
                return False
        return True

    def _rollback(self, journal: dict[str, Any], error: BaseException) -> None:
        journal["error"] = _redacted_error(error)
        self._save(journal, phase="rolling_back")
        rollback_failures: list[str] = []
        for step in reversed(journal["steps"]):
            receipt = step["receipt"]
            if receipt is None:
                continue
            try:
                driver = self._receipt_driver(journal, step)
                if driver is None:
                    raise ComponentDriverError(f"missing driver {step['driver_key']}")
                step["receipt"] = driver.rollback(receipt)
                step["status"] = "rolled_back"
                self._save(journal)
                self._emit_step(journal, step, "rolled-back", outcome="succeeded")
                step["receipt"] = driver.cleanup(step["receipt"])
                step["status"] = "cleaned"
                self._save(journal)
            except Exception as rollback_error:  # recovery journal preserves the impasse
                rollback_failures.append(_redacted_error(rollback_error))
        if rollback_failures:
            journal["error"] = "; ".join(rollback_failures)[:2048]
            self._save(journal, phase="recovery_required")
            raise ComponentRecoveryRequiredError(
                f"transaction {journal['transaction_id']} requires recovery"
            ) from error
        journal["recovery_outcome"] = "rolled_back"
        self._save(journal, phase="rolled_back")
        self.journals.prune_terminal()

    def _cleanup_committed(self, journal: dict[str, Any], *, recovered: bool) -> None:
        failures: list[str] = []
        for step in journal["steps"]:
            receipt = step["receipt"]
            if receipt is None:
                failures.append(f"missing receipt for {step['id']}")
                continue
            if step["status"] == "cleaned":
                continue
            try:
                driver = self._receipt_driver(journal, step)
                if driver is None:
                    raise ComponentDriverError(f"missing driver {step['driver_key']}")
                driver.verify_committed(receipt)
                step["receipt"] = driver.cleanup(receipt)
                step["status"] = "cleaned"
                self._save(journal)
            except Exception as cleanup_error:
                failures.append(_redacted_error(cleanup_error))
        if failures:
            journal["error"] = "; ".join(failures)[:2048]
            self._save(journal, phase="recovery_required")
            raise ComponentRecoveryRequiredError(
                f"transaction {journal['transaction_id']} cleanup requires recovery"
            )
        journal["error"] = None
        journal["recovery_outcome"] = "committed_after_restart" if recovered else "committed"
        self._save(journal, phase="completed")

    def _recover_locked(self) -> list[dict[str, Any]]:
        outcomes: list[dict[str, Any]] = []
        for journal in self.journals.list():
            if journal["phase"] in _TERMINAL_PHASES:
                continue
            for step in journal["steps"]:
                if step["driver_key"] not in self.drivers:
                    journal["error"] = f"missing recovery driver {step['driver_key']}"
                    self._save(journal, phase="recovery_required")
                    raise ComponentRecoveryRequiredError(
                        f"transaction {journal['transaction_id']} has no recovery driver"
                    )
            if self._state_matches_committed_transaction(journal):
                self._cleanup_committed(journal, recovered=True)
                outcome = "committed_after_restart"
            else:
                self._rollback(
                    journal,
                    ComponentTransactionError("incomplete transaction recovered after restart"),
                )
                outcome = "rolled_back_after_restart"
            self.operation_log.emit(
                level="WARNING",
                event_type="components.transaction.recovered",
                component="component-installer",
                message="Incomplete component transaction recovered",
                correlation={
                    "operation_id": journal["operation_id"],
                    "transaction_id": journal["transaction_id"],
                },
                details={"recovery_outcome": outcome},
                outcome="recovered",
                durable=True,
            )
            outcomes.append(
                {"transaction_id": journal["transaction_id"], "outcome": outcome}
            )
        self.journals.prune_terminal()
        return outcomes

    def recover_incomplete(self) -> list[dict[str, Any]]:
        """Recover every nonterminal transaction before accepting new work."""

        with self._lock, self._execution_lock():
            return self._recover_locked()

    def execute(
        self,
        reviewed_plan: Mapping[str, Any],
        *,
        operation_id: str,
    ) -> dict[str, Any]:
        """Execute one unchanged, confirmed plan through explicit drivers."""

        if not _is_safe_operation_id(operation_id):
            raise ComponentPlanRejectedError("operation_id is invalid")
        plan_digest = self._verified_plan_digest(reviewed_plan)
        selected = reviewed_plan.get("selected_components")
        confirmation = reviewed_plan.get("confirmation")
        if not isinstance(selected, list) or not isinstance(confirmation, Mapping):
            raise ComponentPlanRejectedError("reviewed plan shape is invalid")
        confirmed = confirmation.get("confirmed")
        if not isinstance(confirmed, bool):
            raise ComponentPlanRejectedError("reviewed confirmation is invalid")

        with self.operation_log.operation(
            event_type="components.transaction.execute",
            component="component-installer",
            message="Optional component transaction execution",
            correlation={"operation_id": operation_id, "plan_digest": plan_digest},
            details={"selected_components": selected, "confirmed": confirmed},
        ):
            with self._lock, self._execution_lock():
                recovered = self._recover_locked()
                state = self.state_authority.load()
                native_generations = None
                if "native_generations" in reviewed_plan:
                    bindings = reviewed_plan["native_generations"]
                    if not isinstance(bindings, Mapping) or not set(bindings) <= set(selected):
                        raise ComponentPlanRejectedError("native generation selection is invalid")
                    native_generations = {}
                    for component_id in bindings:
                        driver = self.drivers.get(f"component:{component_id}")
                        resolve = getattr(driver, "generation_binding", None)
                        if not callable(resolve):
                            raise ComponentPlanRejectedError("native generation driver is unavailable")
                        native_generations[component_id] = resolve(state)
                current_plan = self.planner.plan(
                    selected,
                    state=state,
                    expensive_work_confirmed=confirmed,
                    repair_components=reviewed_plan.get("repair_components", ()),
                    native_generations=native_generations,
                )
                if current_plan["plan_digest"] != plan_digest:
                    raise ComponentPlanRejectedError(
                        "reviewed plan is stale; catalog, state, selection, or cost changed"
                    )
                if current_plan["blocked"] or not current_plan["execution_ready"]:
                    raise ComponentPlanRejectedError(
                        "reviewed plan is blocked or lacks expensive-work confirmation"
                    )
                if any(
                    item["operation_id"] == operation_id
                    for item in self.journals.list()
                ):
                    raise ComponentPlanRejectedError(
                        "operation_id already belongs to a component transaction"
                    )
                steps = self._steps(current_plan)
                if not steps:
                    return {
                        "status": "no_changes",
                        "operation_id": operation_id,
                        "plan_digest": plan_digest,
                        "state_revision": state["revision"],
                        "recovered_transactions": recovered,
                    }
                journal = self._new_journal(
                    operation_id=operation_id,
                    plan=current_plan,
                    steps=steps,
                )
                self._save(journal)
                try:
                    for step in journal["steps"]:
                        driver = self.drivers[step["driver_key"]]
                        receipt = driver.initialize(
                            transaction_id=journal["transaction_id"], step=step
                        )
                        step["receipt"] = _validate_receipt(receipt, "driver receipt")
                        step["status"] = "initialized"
                        self._save(journal)
                        with self._step_operation(journal, step, "prepare"):
                            receipt = driver.prepare(step["receipt"])
                            step["receipt"] = _validate_receipt(
                                receipt, "driver receipt"
                            )
                            step["status"] = "prepared"
                            self._save(journal)
                            driver.verify_prepared(step["receipt"])
                        self._emit_step(journal, step, "prepared", outcome="succeeded")
                    self._save(journal, phase="prepared")
                    self._save(journal, phase="committing")
                    for step in journal["steps"]:
                        driver = self.drivers[step["driver_key"]]
                        with self._step_operation(journal, step, "commit"):
                            receipt = driver.commit(step["receipt"])
                            step["receipt"] = _validate_receipt(
                                receipt, "driver receipt"
                            )
                            step["status"] = "committed"
                            self._save(journal)
                            driver.verify_committed(step["receipt"])
                            step["status"] = "verified"
                            self._save(journal)
                        self._emit_step(journal, step, "committed", outcome="succeeded")
                    self._save(journal, phase="committed")

                    component_updates: dict[str, dict[str, Any]] = {}
                    group_updates: dict[str, dict[str, Any]] = {}
                    for step in journal["steps"]:
                        update = {
                            "installed_version": step["target"]["version"],
                            "installed_ref": step["target"]["ref"],
                            "shared_dependency_groups": list(
                                step["shared_dependency_groups"]
                            ),
                        }
                        if "installed_native_authority_sha256" in (step["receipt"] or {}):
                            update["installed_native_authority_sha256"] = step["receipt"]["installed_native_authority_sha256"]
                        if step["category"] == "component":
                            component_updates[step["id"]] = update
                        else:
                            group_updates[step["id"]] = update
                    committed_state = self.state_authority.apply_install_transaction(
                        expected_revision=current_plan["state_revision"],
                        operation_id=operation_id,
                        component_updates=component_updates,
                        dependency_group_updates=group_updates,
                    )
                    self._save(journal, phase="state_committed")
                    self._cleanup_committed(journal, recovered=False)
                    self.journals.prune_terminal()
                    return {
                        "status": "installed",
                        "transaction_id": journal["transaction_id"],
                        "operation_id": operation_id,
                        "plan_digest": plan_digest,
                        "state_revision": committed_state["revision"],
                        "installed_components": sorted(component_updates),
                        "installed_dependency_groups": sorted(group_updates),
                        "recovered_transactions": recovered,
                    }
                except Exception as error:
                    if self._state_matches_committed_transaction(journal):
                        journal["error"] = _redacted_error(error)
                        self._save(journal, phase="recovery_required")
                        raise ComponentRecoveryRequiredError(
                            f"transaction {journal['transaction_id']} committed but cleanup needs recovery"
                        ) from error
                    self._rollback(journal, error)
                    raise ComponentTransactionError(
                        f"transaction {journal['transaction_id']} failed and rolled back"
                    ) from error


__all__ = [
    "COMPONENT_TRANSACTION_SCHEMA_VERSION",
    "MAX_COMPONENT_TRANSACTION_BYTES",
    "MAX_COMPONENT_TRANSACTIONS",
    "MAX_MANAGED_TREE_BYTES",
    "MAX_MANAGED_TREE_FILES",
    "ComponentDriverError",
    "ComponentInstallDriver",
    "ComponentPlanRejectedError",
    "ComponentRecoveryRequiredError",
    "ComponentTransactionError",
    "ComponentTransactionExecutor",
    "ComponentTransactionJournalStore",
    "ManagedTreeInstallDriver",
    "component_execution_lock",
    "remove_managed_directory",
    "validate_component_transaction",
]
