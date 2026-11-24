"""Verified workspace checkpoint capture and isolated materialization.

This module deliberately has no HTTP surface.  It composes the existing
bounded repository snapshotter with the content-addressed artifact store and
the additive conversation-history checkpoint catalog.  Callers must still
authorize the source and destination paths before invoking it.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import stat
import tempfile
import time
import uuid
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Sequence

from shared.artifact_store import ArtifactStore
from tq_coding import RepositorySnapshot, RepositorySnapshotter
from tq_coding.snapshot_contracts import normalize_relative_path

from .conversation_history import (
    ConversationHistoryConflict,
    ConversationHistoryError,
    ConversationHistoryStore,
    ConversationHistoryValidation,
    WorkspaceCheckpointRecord,
)


BUNDLE_CONTENT_TYPE = "application/vnd.tq.workspace-checkpoint+zip"
MANIFEST_CONTENT_TYPE = "application/vnd.tq.repository-snapshot+json"
BUNDLE_FORMAT = "tq.workspace-checkpoint.zip.v1"
DEFAULT_MAX_MATERIALIZE_BYTES = 256 * 1024 * 1024
DEFAULT_MAX_MATERIALIZE_FILES = 100_000
_ZIP_TIMESTAMP = (1980, 1, 1, 0, 0, 0)
_REPARSE_POINT = 0x0400
_COPY_CHUNK_BYTES = 1024 * 1024


@dataclass(frozen=True, slots=True)
class MaterializedWorkspace:
    checkpoint_id: str
    source_workspace_id: str
    historical_workspace_id: str
    destination_root: str
    tree_sha256: str
    file_count: int
    total_bytes: int
    lease_id: str


@dataclass(frozen=True, slots=True)
class WorkspaceComparison:
    checkpoint_id: str
    workspace_root: str
    checkpoint_tree_sha256: str
    observed_tree_sha256: str
    identical: bool
    added_paths: tuple[str, ...]
    deleted_paths: tuple[str, ...]
    modified_paths: tuple[str, ...]
    mode_changed_paths: tuple[str, ...]


class WorkspaceCheckpointService:
    """Capture exact admitted bytes and restore them only into a new root."""

    def __init__(
        self,
        history_store: ConversationHistoryStore,
        artifact_store: ArtifactStore,
        *,
        snapshotter: RepositorySnapshotter | None = None,
        max_materialize_bytes: int = DEFAULT_MAX_MATERIALIZE_BYTES,
        max_materialize_files: int = DEFAULT_MAX_MATERIALIZE_FILES,
    ) -> None:
        if not isinstance(history_store, ConversationHistoryStore):
            raise TypeError("history_store must be ConversationHistoryStore")
        if not isinstance(artifact_store, ArtifactStore):
            raise TypeError("artifact_store must be ArtifactStore")
        if not artifact_store.enabled:
            raise ConversationHistoryValidation(
                "workspace checkpoints require the artifact store"
            )
        self.history_store = history_store
        self.artifact_store = artifact_store
        self.snapshotter = snapshotter or RepositorySnapshotter()
        self.max_materialize_bytes = _positive_limit(
            max_materialize_bytes, "max_materialize_bytes"
        )
        self.max_materialize_files = _positive_limit(
            max_materialize_files, "max_materialize_files"
        )

    def capture(
        self,
        repository_root: Path,
        *,
        workspace_id: str,
        workspace_index_generation: int = 0,
        created_session_id: str = "",
        created_event_id: str = "",
        disjoint_roots: Sequence[Path] = (),
        checkpoint_id: str = "",
    ) -> WorkspaceCheckpointRecord:
        """Capture a bounded snapshot and persist its exact content archive."""

        checkpoint_id = checkpoint_id or str(uuid.uuid4())
        created_at_us = time.time_ns() // 1_000
        protected = (*disjoint_roots, self.artifact_store.root.resolve())
        snapshot = self.snapshotter.capture(
            repository_root,
            snapshot_id=str(uuid.uuid4()),
            created_at_us=created_at_us,
            disjoint_roots=protected,
        )
        manifest_bytes = snapshot.canonical_bytes()
        manifest_key = self.artifact_store.put(
            manifest_bytes,
            content_type=MANIFEST_CONTENT_TYPE,
            scope="global",
            tags=["workspace_checkpoint", "manifest"],
        )
        if not manifest_key or self.artifact_store.get(manifest_key, verify=True) != manifest_bytes:
            raise ConversationHistoryError(
                "workspace checkpoint manifest could not be verified"
            )

        bundle_path = self._build_bundle(snapshot)
        try:
            maximum_bundle_bytes = (
                self.snapshotter.policy.max_total_bytes
                + self.snapshotter.policy.max_manifest_bytes
            )
            content_key = self.artifact_store.put_file(
                bundle_path,
                content_type=BUNDLE_CONTENT_TYPE,
                max_bytes=maximum_bundle_bytes,
                scope="global",
                tags=["workspace_checkpoint", "content", BUNDLE_FORMAT],
            )
        finally:
            bundle_path.unlink(missing_ok=True)
        if not content_key or self.artifact_store.verified_path(content_key) is None:
            raise ConversationHistoryError(
                "workspace checkpoint content archive could not be verified"
            )

        changes = [item.to_dict() for item in snapshot.changes]
        untracked = [
            {"path": item.path, "content_sha256": item.content_sha256}
            for item in snapshot.entries
            if "untracked" in item.git_states
        ]
        total_bytes = sum(item.byte_size for item in snapshot.entries)
        return self.history_store.create_workspace_checkpoint(
            checkpoint_id,
            workspace_id=workspace_id,
            repository_root=snapshot.repository_root,
            provider_kind=(
                "git_snapshot_v1" if snapshot.git.available else "directory_snapshot_v1"
            ),
            base_revision=snapshot.git.head_commit or "",
            tree_sha256=snapshot.tree_sha256,
            manifest_artifact_ref=manifest_key,
            content_artifact_ref=content_key,
            dirty_tracked_sha256=_canonical_sha256(changes),
            untracked_manifest_sha256=_canonical_sha256(untracked),
            workspace_index_generation=workspace_index_generation,
            created_session_id=created_session_id,
            created_event_id=created_event_id,
            created_at_us=created_at_us,
            metadata={
                "bundle_format": BUNDLE_FORMAT,
                "entry_count": len(snapshot.entries),
                "excluded_count": len(snapshot.exclusions),
                "policy_sha256": snapshot.policy_sha256,
                "snapshot_id": snapshot.snapshot_id,
                "snapshot_schema_version": snapshot.schema_version,
                "total_bytes": total_bytes,
            },
        )

    def materialize(
        self,
        checkpoint_id: str,
        destination_root: Path,
        *,
        historical_workspace_id: str,
        holder_session_id: str,
        holder_agent_id: str = "",
        lease_ttl_seconds: int = 3_600,
    ) -> MaterializedWorkspace:
        """Restore a ready checkpoint into one new, disjoint directory."""

        record = self.history_store.get_workspace_checkpoint(checkpoint_id)
        if record.state != "ready":
            raise ConversationHistoryConflict(
                f"workspace checkpoint is {record.state}, not ready"
            )
        if not historical_workspace_id or historical_workspace_id == record.workspace_id:
            raise ConversationHistoryValidation(
                "materialization requires a new historical workspace identity"
            )
        destination = _validate_new_destination(
            destination_root,
            source_root=Path(record.repository_root),
            artifact_root=self.artifact_store.root,
        )
        snapshot = self._load_snapshot(record)
        expected_entries = {entry.path: entry for entry in snapshot.entries}
        total_bytes = sum(entry.byte_size for entry in snapshot.entries)
        if len(expected_entries) > self.max_materialize_files:
            raise ConversationHistoryValidation(
                "checkpoint exceeds the materialization file-count boundary"
            )
        if total_bytes > self.max_materialize_bytes:
            raise ConversationHistoryValidation(
                "checkpoint exceeds the materialization byte boundary"
            )
        bundle_path = self.artifact_store.verified_path(record.content_artifact_ref)
        if bundle_path is None:
            raise ConversationHistoryError(
                "workspace checkpoint content archive is missing or corrupt"
            )

        lease_id = str(uuid.uuid4())
        self.history_store.acquire_workspace_lease(
            lease_id,
            workspace_id=historical_workspace_id,
            workspace_root=str(destination),
            holder_session_id=holder_session_id,
            holder_agent_id=holder_agent_id,
            purpose="experiment_write",
            ttl_seconds=lease_ttl_seconds,
            metadata={"checkpoint_id": record.checkpoint_id},
        )
        try:
            destination.mkdir()
            try:
                with zipfile.ZipFile(bundle_path, "r") as archive:
                    members = archive.infolist()
                    names = [normalize_relative_path(member.filename) for member in members]
                    if len(names) != len(set(names)) or set(names) != set(expected_entries):
                        raise ConversationHistoryError(
                            "workspace checkpoint archive does not match its manifest"
                        )
                    for member, path in zip(members, names, strict=True):
                        self._materialize_member(
                            archive,
                            member,
                            expected_entries[path],
                            destination,
                        )
            except BaseException:
                _remove_new_destination(destination)
                raise
        except BaseException:
            try:
                self.history_store.release_workspace_lease(
                    lease_id,
                    holder_session_id=holder_session_id,
                    reason="workspace materialization failed",
                )
            except Exception:
                pass
            raise
        return MaterializedWorkspace(
            checkpoint_id=record.checkpoint_id,
            source_workspace_id=record.workspace_id,
            historical_workspace_id=historical_workspace_id,
            destination_root=str(destination),
            tree_sha256=record.tree_sha256,
            file_count=len(expected_entries),
            total_bytes=total_bytes,
            lease_id=lease_id,
        )

    def compare(
        self,
        checkpoint_id: str,
        workspace_root: Path,
        *,
        disjoint_roots: Sequence[Path] = (),
    ) -> WorkspaceComparison:
        """Compare admitted file identities without mutating either workspace."""

        record = self.history_store.get_workspace_checkpoint(checkpoint_id)
        if record.state != "ready":
            raise ConversationHistoryConflict(
                f"workspace checkpoint is {record.state}, not ready"
            )
        before = self._load_snapshot(record)
        if before.policy_sha256 != self.snapshotter.policy.sha256:
            raise ConversationHistoryValidation(
                "checkpoint policy differs from the active comparison policy"
            )
        after = self.snapshotter.capture(
            workspace_root,
            snapshot_id=str(uuid.uuid4()),
            created_at_us=time.time_ns() // 1_000,
            disjoint_roots=(*disjoint_roots, self.artifact_store.root.resolve()),
        )
        before_entries = {entry.path: entry for entry in before.entries}
        after_entries = {entry.path: entry for entry in after.entries}
        before_paths = set(before_entries)
        after_paths = set(after_entries)
        added = tuple(sorted(after_paths - before_paths))
        deleted = tuple(sorted(before_paths - after_paths))
        modified: list[str] = []
        mode_changed: list[str] = []
        for path in sorted(before_paths & after_paths):
            old = before_entries[path]
            new = after_entries[path]
            if old.content_sha256 != new.content_sha256 or old.kind is not new.kind:
                modified.append(path)
            elif old.mode != new.mode:
                mode_changed.append(path)
        return WorkspaceComparison(
            checkpoint_id=record.checkpoint_id,
            workspace_root=after.repository_root,
            checkpoint_tree_sha256=record.tree_sha256,
            observed_tree_sha256=after.tree_sha256,
            identical=not (added or deleted or modified or mode_changed),
            added_paths=added,
            deleted_paths=deleted,
            modified_paths=tuple(modified),
            mode_changed_paths=tuple(mode_changed),
        )

    def load_snapshot(self, checkpoint_id: str) -> RepositorySnapshot:
        """Load and verify one ready checkpoint manifest without exposing internals."""

        record = self.history_store.get_workspace_checkpoint(checkpoint_id)
        if record.state != "ready":
            raise ConversationHistoryConflict(
                f"workspace checkpoint is {record.state}, not ready"
            )
        return self._load_snapshot(record)

    def _build_bundle(self, snapshot: RepositorySnapshot) -> Path:
        temporary = tempfile.NamedTemporaryFile(
            delete=False,
            dir=str(self.artifact_store.root),
            prefix=".tmp_workspace_checkpoint_",
            suffix=".zip",
        )
        path = Path(temporary.name)
        temporary.close()
        try:
            with zipfile.ZipFile(
                path,
                "w",
                compression=zipfile.ZIP_DEFLATED,
                compresslevel=6,
                allowZip64=True,
            ) as archive:
                for entry in snapshot.entries:
                    payload = self.snapshotter.read_verified(snapshot, entry.path)
                    info = zipfile.ZipInfo(entry.path, date_time=_ZIP_TIMESTAMP)
                    info.compress_type = zipfile.ZIP_DEFLATED
                    info.create_system = 3
                    info.external_attr = (entry.mode & 0xFFFF) << 16
                    archive.writestr(info, payload, compress_type=zipfile.ZIP_DEFLATED)
            return path.resolve(strict=True)
        except BaseException:
            path.unlink(missing_ok=True)
            raise

    def _load_snapshot(self, record: WorkspaceCheckpointRecord) -> RepositorySnapshot:
        manifest = self.artifact_store.get(record.manifest_artifact_ref, verify=True)
        if manifest is None:
            raise ConversationHistoryError(
                "workspace checkpoint manifest is missing or corrupt"
            )
        try:
            value = json.loads(manifest)
            snapshot = RepositorySnapshot.from_dict(value)
        except Exception as exc:
            raise ConversationHistoryError(
                "workspace checkpoint manifest is invalid"
            ) from exc
        expected_provider = (
            "git_snapshot_v1" if snapshot.git.available else "directory_snapshot_v1"
        )
        if (
            snapshot.tree_sha256 != record.tree_sha256
            or snapshot.repository_root != record.repository_root
            or expected_provider != record.provider_kind
            or (snapshot.git.head_commit or "") != record.base_revision
        ):
            raise ConversationHistoryError(
                "workspace checkpoint catalog identity does not match its manifest"
            )
        return snapshot

    @staticmethod
    def _materialize_member(
        archive: zipfile.ZipFile,
        member: zipfile.ZipInfo,
        entry,
        destination: Path,
    ) -> None:
        if member.is_dir() or member.flag_bits & 0x1:
            raise ConversationHistoryError(
                "workspace checkpoint archive contains an unsupported member"
            )
        if member.file_size != entry.byte_size:
            raise ConversationHistoryError(
                "workspace checkpoint member size does not match its manifest"
            )
        target = _contained_target(destination, entry.path)
        _ensure_real_parents(destination, target.parent)
        temporary = tempfile.NamedTemporaryFile(
            delete=False,
            dir=str(target.parent),
            prefix=f".{target.name}.tq-restore-",
        )
        temporary_path = Path(temporary.name)
        digest = hashlib.sha256()
        copied = 0
        try:
            try:
                with archive.open(member, "r") as source:
                    while True:
                        chunk = source.read(_COPY_CHUNK_BYTES)
                        if not chunk:
                            break
                        copied += len(chunk)
                        if copied > entry.byte_size:
                            raise ConversationHistoryError(
                                "workspace checkpoint member exceeds its manifest size"
                            )
                        temporary.write(chunk)
                        digest.update(chunk)
                temporary.flush()
                os.fsync(temporary.fileno())
            finally:
                temporary.close()
            if copied != entry.byte_size or digest.hexdigest() != entry.content_sha256:
                raise ConversationHistoryError(
                    "workspace checkpoint member content does not match its manifest"
                )
            os.replace(temporary_path, target)
            os.chmod(target, entry.mode & 0o777)
        except BaseException:
            try:
                temporary.close()
            except Exception:
                pass
            temporary_path.unlink(missing_ok=True)
            raise


def _canonical_sha256(value: object) -> str:
    payload = json.dumps(
        value,
        ensure_ascii=False,
        allow_nan=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def _positive_limit(value: object, field: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ConversationHistoryValidation(f"{field} must be a positive integer")
    return value


def _validate_new_destination(
    value: Path,
    *,
    source_root: Path,
    artifact_root: Path,
) -> Path:
    if not isinstance(value, Path) or not value.is_absolute():
        raise ConversationHistoryValidation("destination_root must be an absolute Path")
    parent = value.parent.resolve(strict=True)
    parent_stat = parent.lstat()
    if (
        not stat.S_ISDIR(parent_stat.st_mode)
        or int(getattr(parent_stat, "st_file_attributes", 0) or 0) & _REPARSE_POINT
    ):
        raise ConversationHistoryValidation(
            "destination parent must be a real directory"
        )
    destination = parent / value.name
    if os.path.lexists(destination):
        raise ConversationHistoryConflict("destination_root already exists")
    source = source_root.resolve(strict=True)
    artifacts = artifact_root.resolve(strict=True)
    if _overlaps(destination, source) or _overlaps(destination, artifacts):
        raise ConversationHistoryValidation(
            "destination_root must be disjoint from source and artifact roots"
        )
    return destination


def _overlaps(left: Path, right: Path) -> bool:
    try:
        left.relative_to(right)
        return True
    except ValueError:
        pass
    try:
        right.relative_to(left)
        return True
    except ValueError:
        return False


def _contained_target(root: Path, relative: str) -> Path:
    normalized = normalize_relative_path(relative)
    target = root.joinpath(*normalized.split("/"))
    try:
        target.relative_to(root)
    except ValueError as exc:  # defensive; normalize_relative_path already rejects traversal
        raise ConversationHistoryError("checkpoint path escapes destination") from exc
    return target


def _ensure_real_parents(root: Path, parent: Path) -> None:
    relative = parent.relative_to(root)
    current = root
    for part in relative.parts:
        current = current / part
        try:
            metadata = current.lstat()
        except FileNotFoundError:
            current.mkdir()
            metadata = current.lstat()
        if (
            not stat.S_ISDIR(metadata.st_mode)
            or int(getattr(metadata, "st_file_attributes", 0) or 0) & _REPARSE_POINT
        ):
            raise ConversationHistoryError(
                "checkpoint materialization parent is not a real directory"
            )


def _remove_new_destination(destination: Path) -> None:
    if not destination.is_absolute() or not destination.exists():
        return
    shutil.rmtree(destination)
