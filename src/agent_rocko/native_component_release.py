"""Crash-recoverable release of one exact AR-owned native component tree."""

from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping

from .bounded_json import BoundedJsonError, loads_bounded_json, read_bounded_bytes
from .component_transaction import component_execution_lock, remove_managed_directory
from .native_component_usage import native_component_mutation_guard, assert_no_pending_native_maintenance
from .operation_debug_log import OperationDebugLog
from .optional_components import OptionalComponentStateAuthority
from .qualified_native_component import (
    QualifiedNativeComponentLock,
    verify_qualified_native_component_tree,
)


NATIVE_COMPONENT_RELEASE_SCHEMA_VERSION = 1
NATIVE_COMPONENT_RELEASE_PLAN_SCHEMA_VERSION = 1
NATIVE_COMPONENT_RELEASE_JOURNAL_SCHEMA_VERSION = 1
MAX_NATIVE_COMPONENT_RELEASE_JOURNALS = 64
MAX_NATIVE_COMPONENT_RELEASE_JOURNAL_BYTES = 256 * 1024

_OPERATION_ID = re.compile(r"\A[A-Za-z0-9][A-Za-z0-9._:-]{0,127}\Z")
_COMPONENT_ID = re.compile(r"\A[a-z][a-z0-9]*(?:[._-][a-z0-9]+)*\Z")
_SHA256 = re.compile(r"\A[0-9a-f]{64}\Z")
_PLAN_DIGEST = re.compile(r"\Asha256:[0-9a-f]{64}\Z")
_RELEASE_ID = re.compile(r"\Arelease-[0-9a-f]{32}\Z")
_TERMINAL_PHASES = frozenset({"completed", "rolled_back"})
_JOURNAL_PHASES = frozenset(
    {"prepared", "staged", "state_committed", *_TERMINAL_PHASES}
)
_PLAN_FIELDS = frozenset(
    {
        "schema_version",
        "component_id",
        "qualified_lock_sha256",
        "state_revision",
        "installed_target",
        "action",
        "target_present",
        "qualified_source_present",
        "estimated_reclaim_bytes",
        "blocked_reason",
        "executes_commands",
        "plan_digest",
    }
)
_JOURNAL_FIELDS = frozenset(
    {
        "schema_version",
        "release_id",
        "operation_id",
        "component_id",
        "qualified_lock_sha256",
        "plan_digest",
        "state_revision_before",
        "state_revision_after",
        "phase",
        "target_path",
        "target_backup_path",
        "qualified_source_path",
        "qualified_source_backup_path",
        "target_moved",
        "source_moved",
        "created_at_ns",
        "updated_at_ns",
        "error",
    }
)


class NativeComponentReleaseError(RuntimeError):
    """A native component could not be released without losing authority."""


class NativeComponentReleaseRecoveryRequired(NativeComponentReleaseError):
    """State committed but filesystem cleanup needs a bounded retry."""


def _canonical_json(value: Any) -> bytes:
    try:
        payload = json.dumps(
            value,
            ensure_ascii=False,
            allow_nan=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
    except (RecursionError, TypeError, ValueError) as error:
        raise NativeComponentReleaseError("release value must be JSON") from error
    if len(payload) > MAX_NATIVE_COMPONENT_RELEASE_JOURNAL_BYTES:
        raise NativeComponentReleaseError("release value exceeds its byte limit")
    return payload


def _plan_digest(value: Mapping[str, Any]) -> str:
    payload = {key: item for key, item in value.items() if key != "plan_digest"}
    return "sha256:" + hashlib.sha256(_canonical_json(payload)).hexdigest()


def _fsync_directory(path: Path) -> None:
    if os.name == "nt":
        return
    descriptor = os.open(path, os.O_RDONLY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def _managed_child(path: Path, root: Path, label: str) -> Path:
    resolved_root = root.resolve(strict=False)
    resolved = path.resolve(strict=False)
    if resolved == resolved_root or resolved_root not in resolved.parents:
        raise NativeComponentReleaseError(f"{label} escaped its managed root")
    return resolved


def _target_state(
    state: Mapping[str, Any], component_id: str
) -> Mapping[str, Any] | None:
    components = state.get("components")
    if not isinstance(components, Mapping):
        raise NativeComponentReleaseError("component state has no component mapping")
    entry = components.get(component_id)
    if entry is not None and not isinstance(entry, Mapping):
        raise NativeComponentReleaseError("component state entry is invalid")
    return entry


def build_native_component_release_plan(
    lock: QualifiedNativeComponentLock,
    state_authority: OptionalComponentStateAuthority,
    install_root: str | Path,
) -> dict[str, Any]:
    """Build a read-only exact release plan for user review."""

    if not isinstance(lock, QualifiedNativeComponentLock):
        raise TypeError("lock must be a QualifiedNativeComponentLock")
    if not isinstance(state_authority, OptionalComponentStateAuthority):
        raise TypeError("state_authority must be OptionalComponentStateAuthority")
    root = Path(os.path.abspath(os.fspath(install_root)))
    target = root / "components" / lock.component_id
    source = root / ".qualified-component-sources" / lock.lock_sha256
    target_present = target.exists() or target.is_symlink()
    source_present = source.exists() or source.is_symlink()
    state = state_authority.observe()
    entry = _target_state(state, lock.component_id)
    installed_target = None
    blocked_reason = None
    if entry is None or entry.get("status") == "absent":
        action = "no_changes"
        if target_present:
            action = "blocked"
            blocked_reason = "component target exists without installed state"
        elif source_present:
            action = "blocked"
            blocked_reason = "qualified source exists without installed state"
    elif entry.get("status") != "installed":
        action = "blocked"
        blocked_reason = f"component state is {entry.get('status')}"
    else:
        installed_target = {
            "version": entry.get("installed_version"),
            "ref": entry.get("installed_ref"),
        }
        if installed_target != {
            "version": lock.target_version,
            "ref": lock.target_ref,
        }:
            action = "blocked"
            blocked_reason = "installed target differs from the current qualified lock"
        elif not target_present:
            action = "blocked"
            blocked_reason = "installed state has no component target"
        elif target.is_symlink() or not target.is_dir():
            action = "blocked"
            blocked_reason = "component target is not a real directory"
        else:
            action = "remove"
    estimated = sum(payload.bytes for payload in lock.payloads)
    if source_present:
        estimated *= 2
    plan = {
        "schema_version": NATIVE_COMPONENT_RELEASE_PLAN_SCHEMA_VERSION,
        "component_id": lock.component_id,
        "qualified_lock_sha256": lock.lock_sha256,
        "state_revision": state["revision"],
        "installed_target": installed_target,
        "action": action,
        "target_present": target_present,
        "qualified_source_present": source_present,
        "estimated_reclaim_bytes": estimated if action == "remove" else 0,
        "blocked_reason": blocked_reason,
        "executes_commands": False,
    }
    plan["plan_digest"] = _plan_digest(plan)
    return validate_native_component_release_plan(plan, lock)


def validate_native_component_release_plan(
    value: Mapping[str, Any],
    lock: QualifiedNativeComponentLock,
) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        raise TypeError("native component release plan must be a mapping")
    if not isinstance(lock, QualifiedNativeComponentLock):
        raise TypeError("lock must be a QualifiedNativeComponentLock")
    if set(value) != _PLAN_FIELDS:
        raise NativeComponentReleaseError("release plan has incorrect fields")
    schema_version = value["schema_version"]
    if isinstance(schema_version, bool) or schema_version != 1:
        raise NativeComponentReleaseError("release plan schema is unsupported")
    if (
        value["component_id"] != lock.component_id
        or value["qualified_lock_sha256"] != lock.lock_sha256
        or value["executes_commands"] is not False
    ):
        raise NativeComponentReleaseError("release plan differs from its qualified lock")
    if value["action"] not in {"remove", "no_changes", "blocked"}:
        raise NativeComponentReleaseError("release plan action is invalid")
    for field in ("target_present", "qualified_source_present"):
        if not isinstance(value[field], bool):
            raise NativeComponentReleaseError(f"release plan {field} is invalid")
    for field in ("state_revision", "estimated_reclaim_bytes"):
        item = value[field]
        if isinstance(item, bool) or not isinstance(item, int) or item < 0:
            raise NativeComponentReleaseError(f"release plan {field} is invalid")
    target = value["installed_target"]
    if target is not None and (
        not isinstance(target, Mapping)
        or set(target) != {"version", "ref"}
        or any(
            item is not None and (not isinstance(item, str) or not item)
            for item in target.values()
        )
    ):
        raise NativeComponentReleaseError("release plan installed_target is invalid")
    reason = value["blocked_reason"]
    if reason is not None and (
        not isinstance(reason, str) or not reason or len(reason) > 2048
    ):
        raise NativeComponentReleaseError("release plan blocked_reason is invalid")
    if (value["action"] == "blocked") != (reason is not None):
        raise NativeComponentReleaseError("release plan blocked state is inconsistent")
    expected_target = {
        "version": lock.target_version,
        "ref": lock.target_ref,
    }
    if value["action"] == "remove" and (
        target != expected_target
        or value["target_present"] is not True
        or value["estimated_reclaim_bytes"] <= 0
    ):
        raise NativeComponentReleaseError("release removal plan is inconsistent")
    if value["action"] == "no_changes" and (
        target is not None
        or value["target_present"] is not False
        or value["qualified_source_present"] is not False
        or value["estimated_reclaim_bytes"] != 0
    ):
        raise NativeComponentReleaseError("release no-change plan is inconsistent")
    if value["action"] == "blocked" and value["estimated_reclaim_bytes"] != 0:
        raise NativeComponentReleaseError("blocked release plan claims reclaimed bytes")
    claimed = value["plan_digest"]
    if not isinstance(claimed, str) or _PLAN_DIGEST.fullmatch(claimed) is None:
        raise NativeComponentReleaseError("release plan digest is invalid")
    if claimed != _plan_digest(value):
        raise NativeComponentReleaseError("release plan digest differs from its content")
    return json.loads(_canonical_json(dict(value)))


def validate_native_component_release_journal(value: Any) -> dict[str, Any]:
    optional = {"installed_native_authority_sha256"}
    if (not isinstance(value, dict) or not _JOURNAL_FIELDS <= set(value)
            or set(value) - _JOURNAL_FIELDS - optional):
        raise NativeComponentReleaseError("release journal has incorrect fields")
    if "installed_native_authority_sha256" in value:
        digest = value["installed_native_authority_sha256"]
        if not isinstance(digest, str) or _SHA256.fullmatch(digest) is None:
            raise NativeComponentReleaseError("release installed authority digest is invalid")
    if (
        isinstance(value["schema_version"], bool)
        or value["schema_version"]
        != NATIVE_COMPONENT_RELEASE_JOURNAL_SCHEMA_VERSION
    ):
        raise NativeComponentReleaseError("release journal schema is unsupported")
    if not isinstance(value["release_id"], str) or _RELEASE_ID.fullmatch(
        value["release_id"]
    ) is None:
        raise NativeComponentReleaseError("release journal id is invalid")
    if not isinstance(value["operation_id"], str) or _OPERATION_ID.fullmatch(
        value["operation_id"]
    ) is None:
        raise NativeComponentReleaseError("release journal operation is invalid")
    if not isinstance(value["component_id"], str) or _COMPONENT_ID.fullmatch(
        value["component_id"]
    ) is None:
        raise NativeComponentReleaseError("release journal component is invalid")
    if not isinstance(value["qualified_lock_sha256"], str) or _SHA256.fullmatch(
        value["qualified_lock_sha256"]
    ) is None:
        raise NativeComponentReleaseError("release journal lock digest is invalid")
    if not isinstance(value["plan_digest"], str) or _PLAN_DIGEST.fullmatch(
        value["plan_digest"]
    ) is None:
        raise NativeComponentReleaseError("release journal plan digest is invalid")
    if value["phase"] not in _JOURNAL_PHASES:
        raise NativeComponentReleaseError("release journal phase is invalid")
    for field in (
        "target_path",
        "target_backup_path",
        "qualified_source_path",
        "qualified_source_backup_path",
    ):
        item = value[field]
        if not isinstance(item, str) or not Path(item).is_absolute() or len(item) > 4096:
            raise NativeComponentReleaseError(f"release journal {field} is invalid")
    for field in ("target_moved", "source_moved"):
        if not isinstance(value[field], bool):
            raise NativeComponentReleaseError(f"release journal {field} is invalid")
    for field in ("state_revision_before", "created_at_ns", "updated_at_ns"):
        item = value[field]
        if isinstance(item, bool) or not isinstance(item, int) or item < 0:
            raise NativeComponentReleaseError(f"release journal {field} is invalid")
    if value["created_at_ns"] < 1 or value["updated_at_ns"] < value["created_at_ns"]:
        raise NativeComponentReleaseError("release journal timestamps are invalid")
    revision_after = value["state_revision_after"]
    if revision_after is not None and (
        isinstance(revision_after, bool)
        or not isinstance(revision_after, int)
        or revision_after < value["state_revision_before"] + 1
    ):
        raise NativeComponentReleaseError("release journal final revision is invalid")
    if (value["phase"] in {"state_committed", "completed"}) != (
        revision_after is not None
    ):
        raise NativeComponentReleaseError("release journal revision phase is inconsistent")
    if value["phase"] == "rolled_back" and (
        value["target_moved"] or value["source_moved"]
    ):
        raise NativeComponentReleaseError("rolled-back release journal claims moved trees")
    error = value["error"]
    if error is not None and (
        not isinstance(error, str) or not error or len(error) > 2048
    ):
        raise NativeComponentReleaseError("release journal error is invalid")
    return json.loads(_canonical_json(value))


class NativeComponentReleaseJournalStore:
    def __init__(self, component_state_root: str | Path) -> None:
        self.root = Path(component_state_root).resolve(strict=False) / "release-journals"

    def _ensure_root(self) -> None:
        if self.root.exists() and (self.root.is_symlink() or not self.root.is_dir()):
            raise NativeComponentReleaseError(
                "release journal root must be a real directory"
            )
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)

    def _path(self, release_id: str) -> Path:
        if _RELEASE_ID.fullmatch(release_id) is None:
            raise NativeComponentReleaseError("release journal id is invalid")
        return self.root / f"{release_id}.json"

    def write(self, journal: Mapping[str, Any]) -> dict[str, Any]:
        value = validate_native_component_release_journal(dict(journal))
        value["updated_at_ns"] = max(time.time_ns(), value["created_at_ns"])
        payload = _canonical_json(value) + b"\n"
        self._ensure_root()
        descriptor, temporary_name = tempfile.mkstemp(
            prefix=f".{value['release_id']}.", suffix=".tmp", dir=self.root
        )
        temporary = Path(temporary_name)
        try:
            with os.fdopen(descriptor, "wb") as stream:
                stream.write(payload)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, self._path(value["release_id"]))
            _fsync_directory(self.root)
        finally:
            try:
                temporary.unlink()
            except FileNotFoundError:
                pass
        return value

    def load(self, release_id: str) -> dict[str, Any]:
        path = self._path(release_id)
        if path.is_symlink() or not path.is_file():
            raise NativeComponentReleaseError("release journal must be a regular file")
        raw = read_bounded_bytes(
            path, max_bytes=MAX_NATIVE_COMPONENT_RELEASE_JOURNAL_BYTES
        )
        try:
            value = loads_bounded_json(
                raw, max_bytes=MAX_NATIVE_COMPONENT_RELEASE_JOURNAL_BYTES
            )
        except (BoundedJsonError, UnicodeError, json.JSONDecodeError) as error:
            raise NativeComponentReleaseError("release journal is invalid JSON") from error
        return validate_native_component_release_journal(value)

    def list(self) -> list[dict[str, Any]]:
        if not self.root.exists():
            return []
        self._ensure_root()
        paths = sorted(self.root.glob("release-*.json"))
        if len(paths) > MAX_NATIVE_COMPONENT_RELEASE_JOURNALS * 4:
            raise NativeComponentReleaseError("release journal count exceeds its bound")
        return [self.load(path.stem) for path in paths]

    def prune_terminal(self) -> None:
        terminal = [
            item for item in self.list() if item["phase"] in _TERMINAL_PHASES
        ]
        terminal.sort(key=lambda item: (item["updated_at_ns"], item["release_id"]))
        for journal in terminal[:-MAX_NATIVE_COMPONENT_RELEASE_JOURNALS]:
            path = self._path(journal["release_id"])
            if path.is_file() and not path.is_symlink():
                path.unlink()
        if self.root.exists():
            _fsync_directory(self.root)


@dataclass(frozen=True)
class NativeComponentReleaseReceipt:
    schema_version: int
    release_id: str
    component_id: str
    qualified_lock_sha256: str
    operation_id: str
    plan_digest: str
    status: str
    state_revision: int
    estimated_reclaim_bytes: int
    journal_phase: str | None
    recovered_release_ids: tuple[str, ...]
    h2_lease_id: str | None

    def __post_init__(self) -> None:
        if self.schema_version != NATIVE_COMPONENT_RELEASE_SCHEMA_VERSION:
            raise ValueError("release receipt schema is unsupported")
        if _RELEASE_ID.fullmatch(self.release_id) is None:
            raise ValueError("release receipt id is invalid")
        if not self.component_id:
            raise ValueError("release receipt component is invalid")
        if _SHA256.fullmatch(self.qualified_lock_sha256) is None:
            raise ValueError("release receipt lock digest is invalid")
        if _OPERATION_ID.fullmatch(self.operation_id) is None:
            raise ValueError("release receipt operation is invalid")
        if _PLAN_DIGEST.fullmatch(self.plan_digest) is None:
            raise ValueError("release receipt plan digest is invalid")
        if self.status not in {"released", "no_changes"}:
            raise ValueError("release receipt status is invalid")
        if (
            isinstance(self.state_revision, bool)
            or not isinstance(self.state_revision, int)
            or self.state_revision < 0
        ):
            raise ValueError("release receipt state revision is invalid")
        if (
            isinstance(self.estimated_reclaim_bytes, bool)
            or not isinstance(self.estimated_reclaim_bytes, int)
            or self.estimated_reclaim_bytes < 0
        ):
            raise ValueError("release receipt reclaim estimate is invalid")
        if self.status == "released" and self.journal_phase != "completed":
            raise ValueError("released receipt has no completed journal")
        if self.status == "no_changes" and self.journal_phase is not None:
            raise ValueError("no-change receipt cannot claim a journal phase")
        if any(_RELEASE_ID.fullmatch(item) is None for item in self.recovered_release_ids):
            raise ValueError("release receipt recovery ids are invalid")
        if (
            len(self.recovered_release_ids) > MAX_NATIVE_COMPONENT_RELEASE_JOURNALS
            or len(set(self.recovered_release_ids)) != len(self.recovered_release_ids)
        ):
            raise ValueError("release receipt recovery ids are not bounded and unique")
        if self.h2_lease_id is not None and (
            not isinstance(self.h2_lease_id, str)
            or not self.h2_lease_id
            or len(self.h2_lease_id) > 256
        ):
            raise ValueError("release receipt H2 lease id is invalid")

    def as_dict(self) -> dict[str, Any]:
        value = {field: getattr(self, field) for field in self.__dataclass_fields__}
        value["recovered_release_ids"] = list(self.recovered_release_ids)
        return value


class NativeComponentReleaser:
    """Release exact managed trees with journaled rollback and restart recovery."""

    def __init__(
        self,
        *,
        state_authority: OptionalComponentStateAuthority,
        operation_log: OperationDebugLog,
        install_root: str | Path,
    ) -> None:
        if not isinstance(state_authority, OptionalComponentStateAuthority):
            raise TypeError("state_authority must be OptionalComponentStateAuthority")
        if not isinstance(operation_log, OperationDebugLog):
            raise TypeError("operation_log must be OperationDebugLog")
        self.state_authority = state_authority
        self.operation_log = operation_log
        self.install_root = Path(os.path.abspath(os.fspath(install_root)))
        self.work_root = self.install_root / ".component-releases"
        self.journals = NativeComponentReleaseJournalStore(state_authority.root)

    def plan(self, lock: QualifiedNativeComponentLock) -> dict[str, Any]:
        return build_native_component_release_plan(
            lock, self.state_authority, self.install_root
        )

    def _paths(
        self, lock: QualifiedNativeComponentLock, release_id: str, *, legacy: bool = False
    ) -> tuple[Path, Path, Path, Path, Path]:
        target = _managed_child(
            self.install_root / "components" / lock.component_id,
            self.install_root,
            "component target",
        )
        source = _managed_child(
            self.install_root / ".qualified-component-sources" / lock.lock_sha256,
            self.install_root,
            "qualified source",
        )
        # Ownership is visible atomically with mkdir, including a crash
        # before any payload is moved. Bare IDs remain recoverable below.
        work_name = release_id if legacy else f"{lock.component_id}--{release_id}"
        work = _managed_child(
            self.work_root / work_name, self.install_root, "release work root"
        )
        target_backup = _managed_child(
            work / "component", self.install_root, "component release backup"
        )
        source_backup = _managed_child(
            work / "qualified-source", self.install_root, "source release backup"
        )
        return target, source, work, target_backup, source_backup

    def _journal_paths(
        self,
        lock: QualifiedNativeComponentLock,
        journal: Mapping[str, Any],
    ) -> tuple[Path, Path, Path, Path, Path]:
        if (
            journal["component_id"] != lock.component_id
            or journal["qualified_lock_sha256"] != lock.lock_sha256
        ):
            raise NativeComponentReleaseError(
                "release journal differs from the qualified lock"
            )
        claimed = (
            journal["target_path"],
            journal["qualified_source_path"],
            journal["target_backup_path"],
            journal["qualified_source_backup_path"],
        )
        for legacy in (False, True):
            paths = self._paths(lock, journal["release_id"], legacy=legacy)
            expected = tuple(str(paths[index]) for index in (0, 1, 3, 4))
            if claimed == expected:
                return paths
        raise NativeComponentReleaseError("release journal paths are not canonical")

    def _save(self, journal: dict[str, Any], phase: str) -> dict[str, Any]:
        journal["phase"] = phase
        written = self.journals.write(journal)
        journal.update(written)
        return journal

    def _state_committed(self, journal: Mapping[str, Any]) -> tuple[bool, int]:
        state = self.state_authority.load()
        entry = _target_state(state, journal["component_id"])
        committed = bool(
            entry is not None
            and entry.get("status") == "absent"
            and entry.get("last_operation_id") == journal["operation_id"]
        )
        return committed, int(state["revision"])

    def _restore(
        self, lock: QualifiedNativeComponentLock, journal: dict[str, Any]
    ) -> None:
        target, source, work, target_backup, source_backup = self._journal_paths(
            lock, journal
        )
        if target_backup.exists() or target_backup.is_symlink():
            if target.exists() or target.is_symlink():
                raise NativeComponentReleaseRecoveryRequired(
                    "component target and release backup both exist"
                )
            if target_backup.is_symlink() or not target_backup.is_dir():
                raise NativeComponentReleaseRecoveryRequired(
                    "component release backup is unsafe"
                )
            target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            os.replace(target_backup, target)
            _fsync_directory(target.parent)
        if source_backup.exists() or source_backup.is_symlink():
            if source.exists() or source.is_symlink():
                raise NativeComponentReleaseRecoveryRequired(
                    "qualified source and release backup both exist"
                )
            if source_backup.is_symlink() or not source_backup.is_dir():
                raise NativeComponentReleaseRecoveryRequired(
                    "qualified source release backup is unsafe"
                )
            source.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            os.replace(source_backup, source)
            _fsync_directory(source.parent)
        if work.exists() or work.is_symlink():
            remove_managed_directory(work, self.install_root)
        journal["target_moved"] = False
        journal["source_moved"] = False
        self._save(journal, "rolled_back")

    def _complete(
        self,
        lock: QualifiedNativeComponentLock,
        journal: dict[str, Any],
        state_revision: int,
    ) -> None:
        target, source, work, _target_backup, _source_backup = self._journal_paths(
            lock, journal
        )
        if target.exists() or target.is_symlink():
            raise NativeComponentReleaseRecoveryRequired(
                "released component target still exists"
            )
        if source.exists() or source.is_symlink():
            raise NativeComponentReleaseRecoveryRequired(
                "released qualified source still exists"
            )
        if work.exists() or work.is_symlink():
            remove_managed_directory(work, self.install_root)
            if self.work_root.exists() and not any(self.work_root.iterdir()):
                self.work_root.rmdir()
        journal["state_revision_after"] = state_revision
        self._save(journal, "completed")

    def _recover_locked(
        self, lock: QualifiedNativeComponentLock
    ) -> tuple[str, ...]:
        recovered: list[str] = []
        for journal in self.journals.list():
            if journal["phase"] in _TERMINAL_PHASES:
                continue
            recovery_lock = lock
            digest = journal.get("installed_native_authority_sha256")
            if digest is not None:
                from .native_installed_authority import NativeInstalledAuthorityStore
                _authority, _component, recovery_lock = NativeInstalledAuthorityStore(self.install_root).read(digest)
            if (
                journal["component_id"] != lock.component_id
                or recovery_lock.component_id != lock.component_id
                or journal["qualified_lock_sha256"] != recovery_lock.lock_sha256
            ):
                raise NativeComponentReleaseRecoveryRequired(
                    "another native release needs its exact qualified lock for recovery"
                )
            committed, state_revision = self._state_committed(journal)
            if committed:
                self._complete(recovery_lock, journal, state_revision)
            elif journal["phase"] in {"prepared", "staged"}:
                state = self.state_authority.load()
                entry = _target_state(state, lock.component_id)
                if (
                    int(state["revision"]) != journal["state_revision_before"]
                    or entry is None
                    or entry.get("status") != "installed"
                    or entry.get("installed_version") != recovery_lock.target_version
                    or entry.get("installed_ref") != recovery_lock.target_ref
                    or (digest is not None and entry.get("installed_native_authority_sha256") != digest)
                ):
                    raise NativeComponentReleaseRecoveryRequired(
                        "release recovery cannot prove the pre-release state"
                    )
                self._restore(recovery_lock, journal)
            else:
                raise NativeComponentReleaseRecoveryRequired(
                    "release journal claims committed state that is not authoritative"
                )
            recovered.append(journal["release_id"])
        self.journals.prune_terminal()
        return tuple(recovered)

    def recover(self, lock: QualifiedNativeComponentLock) -> tuple[str, ...]:
        with component_execution_lock(self.state_authority.root), native_component_mutation_guard(self.install_root, lock.component_id, allow_releases=True):
            return self._recover_locked(lock)

    def release(
        self,
        lock: QualifiedNativeComponentLock,
        reviewed_plan: Mapping[str, Any],
        *,
        confirmed: bool,
        operation_id: str,
        h2_lease_id: str | None = None,
    ) -> NativeComponentReleaseReceipt:
        if not isinstance(lock, QualifiedNativeComponentLock):
            raise TypeError("lock must be a QualifiedNativeComponentLock")
        if not isinstance(confirmed, bool):
            raise TypeError("confirmed must be a boolean")
        if not confirmed:
            raise NativeComponentReleaseError(
                "native component release requires explicit user confirmation"
            )
        if not isinstance(operation_id, str) or _OPERATION_ID.fullmatch(
            operation_id
        ) is None:
            raise NativeComponentReleaseError("operation_id is invalid")
        reviewed = validate_native_component_release_plan(reviewed_plan, lock)
        release_id = f"release-{uuid.uuid4().hex}"
        with self.operation_log.operation(
            event_type="components.native.release",
            component="native-component-releaser",
            message="Qualified native component release",
            correlation={
                "component_id": lock.component_id,
                "operation_id": operation_id,
                "qualified_lock_sha256": lock.lock_sha256,
            },
            details={
                "plan_digest": reviewed["plan_digest"],
                "confirmed": confirmed,
                "h2_lease_id": h2_lease_id,
            },
        ):
            with component_execution_lock(self.state_authority.root), native_component_mutation_guard(self.install_root, lock.component_id, allow_releases=True):
                recovered = self._recover_locked(lock)
                assert_no_pending_native_maintenance(self.install_root, lock.component_id)
                current = self.plan(lock)
                if current != reviewed:
                    raise NativeComponentReleaseError(
                        "reviewed release plan is stale or was modified"
                    )
                if current["action"] == "blocked":
                    raise NativeComponentReleaseError(
                        current["blocked_reason"] or "release plan is blocked"
                    )
                if current["action"] == "no_changes":
                    return NativeComponentReleaseReceipt(
                        NATIVE_COMPONENT_RELEASE_SCHEMA_VERSION,
                        release_id,
                        lock.component_id,
                        lock.lock_sha256,
                        operation_id,
                        current["plan_digest"],
                        "no_changes",
                        current["state_revision"],
                        0,
                        None,
                        recovered,
                        h2_lease_id,
                    )
                if any(
                    item["operation_id"] == operation_id
                    for item in self.journals.list()
                ):
                    raise NativeComponentReleaseError(
                        "operation_id already belongs to a native release"
                    )
                target, source, work, target_backup, source_backup = self._paths(
                    lock, release_id
                )
                _manifest, target_bytes = verify_qualified_native_component_tree(
                    lock, target
                )
                source_bytes = 0
                if source.exists() or source.is_symlink():
                    if source.is_symlink() or not source.is_dir():
                        raise NativeComponentReleaseError(
                            "qualified component source is unsafe"
                        )
                    _manifest, source_bytes = verify_qualified_native_component_tree(
                        lock, source
                    )
                now_ns = max(time.time_ns(), 1)
                journal = {
                    "schema_version": NATIVE_COMPONENT_RELEASE_JOURNAL_SCHEMA_VERSION,
                    "release_id": release_id,
                    "operation_id": operation_id,
                    "component_id": lock.component_id,
                    "qualified_lock_sha256": lock.lock_sha256,
                    "plan_digest": current["plan_digest"],
                    "state_revision_before": current["state_revision"],
                    "state_revision_after": None,
                    "phase": "prepared",
                    "target_path": str(target),
                    "target_backup_path": str(target_backup),
                    "qualified_source_path": str(source),
                    "qualified_source_backup_path": str(source_backup),
                    "target_moved": False,
                    "source_moved": False,
                    "created_at_ns": now_ns,
                    "updated_at_ns": now_ns,
                    "error": None,
                }
                installed = self.state_authority.observe()["components"].get(lock.component_id, {})
                if "installed_native_authority_sha256" in installed:
                    from .native_installed_authority import NativeInstalledAuthorityStore
                    selected = NativeInstalledAuthorityStore(self.install_root).selected(lock.component_id, installed)
                    if selected[2].lock_sha256 != lock.lock_sha256:
                        raise NativeComponentReleaseError("release differs from the selected installed authority")
                    journal["installed_native_authority_sha256"] = installed["installed_native_authority_sha256"]
                self._save(journal, "prepared")
                try:
                    work.mkdir(parents=True, exist_ok=False, mode=0o700)
                    for directory in (work, self.work_root, self.install_root):
                        _fsync_directory(directory)
                    os.replace(target, target_backup)
                    _fsync_directory(work)
                    _fsync_directory(target.parent)
                    journal["target_moved"] = True
                    self._save(journal, "prepared")
                    if source.exists():
                        os.replace(source, source_backup)
                        _fsync_directory(work)
                        _fsync_directory(source.parent)
                        journal["source_moved"] = True
                        self._save(journal, "prepared")
                    self._save(journal, "staged")
                    state = self.state_authority.record_component_state(
                        lock.component_id,
                        status="absent",
                        expected_revision=current["state_revision"],
                        shared_dependency_groups=(),
                        operation_id=operation_id,
                    )
                    journal["state_revision_after"] = state["revision"]
                    self._save(journal, "state_committed")
                    self._complete(lock, journal, int(state["revision"]))
                    self.journals.prune_terminal()
                except Exception as error:
                    journal["error"] = (
                        f"{type(error).__name__}: {error}"[:2048]
                    )
                    committed, state_revision = self._state_committed(journal)
                    if committed:
                        journal["state_revision_after"] = state_revision
                        self._save(journal, "state_committed")
                        raise NativeComponentReleaseRecoveryRequired(
                            "native release committed but cleanup needs recovery"
                        ) from error
                    try:
                        self._restore(lock, journal)
                    except Exception as recovery_error:
                        raise NativeComponentReleaseRecoveryRequired(
                            "native release failed and rollback needs recovery"
                        ) from recovery_error
                    raise NativeComponentReleaseError(
                        "native component release failed and rolled back"
                    ) from error
                return NativeComponentReleaseReceipt(
                    NATIVE_COMPONENT_RELEASE_SCHEMA_VERSION,
                    release_id,
                    lock.component_id,
                    lock.lock_sha256,
                    operation_id,
                    current["plan_digest"],
                    "released",
                    int(journal["state_revision_after"]),
                    target_bytes + source_bytes,
                    "completed",
                    recovered,
                    h2_lease_id,
                )


__all__ = [
    "MAX_NATIVE_COMPONENT_RELEASE_JOURNALS",
    "MAX_NATIVE_COMPONENT_RELEASE_JOURNAL_BYTES",
    "NATIVE_COMPONENT_RELEASE_JOURNAL_SCHEMA_VERSION",
    "NATIVE_COMPONENT_RELEASE_PLAN_SCHEMA_VERSION",
    "NATIVE_COMPONENT_RELEASE_SCHEMA_VERSION",
    "NativeComponentReleaseError",
    "NativeComponentReleaseJournalStore",
    "NativeComponentReleaseReceipt",
    "NativeComponentReleaseRecoveryRequired",
    "NativeComponentReleaser",
    "build_native_component_release_plan",
    "validate_native_component_release_journal",
    "validate_native_component_release_plan",
]
