"""Bounded durable storage for one TTS job lifecycle handle."""

from __future__ import annotations

import os
import json
import stat
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Optional, Union

from .shared_ingress import SharedIngressGateway
from .tts_job_lifecycle import TtsJobLifecycleHandle
from .tts_route import TTS_ROUTE_SUCCESS, resolve_tts_route


class TtsJobLifecycleCheckpointError(ValueError):
    """Raised when a lifecycle checkpoint cannot be safely persisted or read."""


TTS_JOB_LIFECYCLE_CHECKPOINT_NEWLY_RETIRED = "newly_retired"
TTS_JOB_LIFECYCLE_CHECKPOINT_ALREADY_RETIRED = "already_retired"
TTS_JOB_LIFECYCLE_CHECKPOINT_ABSENT = "absent"
TTS_JOB_LIFECYCLE_CHECKPOINT_ACTIVE = "active"
TTS_JOB_LIFECYCLE_CHECKPOINT_RETIRING = "retiring"
TTS_JOB_LIFECYCLE_CHECKPOINT_RETIRED = "retired"

_TTS_JOB_LIFECYCLE_ARTIFACT_CHECKPOINT_SCHEMA_VERSION = 1
_TTS_JOB_LIFECYCLE_ARTIFACT_CHECKPOINT_FIELDS = frozenset(
    ("schema_version", "handle", "artifact_id", "max_bytes")
)


@dataclass(frozen=True)
class TtsJobLifecycleCheckpointRetirementResult:
    """Result of explicitly acknowledging delivery of a lifecycle artifact."""

    status: str
    path: Path


@dataclass(frozen=True)
class TtsJobLifecycleCheckpoint:
    """A validated checkpoint, optionally including durable artifact intent."""

    handle: TtsJobLifecycleHandle
    artifact_id: Optional[str] = None
    max_bytes: Optional[int] = None


@dataclass(frozen=True)
class TtsJobLifecycleCheckpointState:
    """Validated state of the active checkpoint and its retirement siblings."""

    state: str
    handle: Optional[TtsJobLifecycleHandle] = None
    artifact_id: Optional[str] = None
    max_bytes: Optional[int] = None


class TtsJobLifecycleCheckpointStore:
    """Persist and restore bounded lifecycle checkpoints at a selected path."""

    def __init__(
        self,
        path: Union[str, Path, int, None] = None,
        *,
        max_size: Optional[int] = None,
        max_bytes: Optional[int] = None,
    ) -> None:
        # A path may be bound at construction, or supplied to each operation.
        # Accepting the positional integer keeps the size-only form concise.
        if isinstance(path, int) and not isinstance(path, bool) and max_size is None:
            max_size, path = path, None
        if max_size is None:
            max_size = max_bytes
        elif max_bytes is not None:
            raise TypeError("specify only one of max_size and max_bytes")
        if isinstance(max_size, bool) or not isinstance(max_size, int) or max_size <= 0:
            raise ValueError("max_size must be a positive integer")
        self.path = None if path is None else Path(path).expanduser()
        self.max_size = max_size

    def _target(self, path: Union[str, Path, None]) -> Path:
        selected = self.path if path is None else Path(path).expanduser()
        if selected is None:
            raise ValueError("checkpoint path must be supplied")
        return selected

    def save(
        self,
        handle: TtsJobLifecycleHandle,
        path: Union[str, Path, None] = None,
        *,
        artifact_id: Optional[str] = None,
        max_bytes: Optional[int] = None,
    ) -> Path:
        if not isinstance(handle, TtsJobLifecycleHandle):
            raise TypeError("handle must be a TtsJobLifecycleHandle")
        try:
            data = _encode_checkpoint(handle, artifact_id, max_bytes)
        except (TypeError, ValueError) as error:
            raise TtsJobLifecycleCheckpointError("handle is not a valid checkpoint") from error
        if len(data) > self.max_size:
            raise TtsJobLifecycleCheckpointError("checkpoint exceeds max_size")

        target = self._target(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        previous_data = _read_previous_checkpoint(target, self.max_size)
        fd, temporary_name = tempfile.mkstemp(
            prefix=f".{target.name}.", suffix=".tmp", dir=str(target.parent)
        )
        temporary = Path(temporary_name)
        try:
            with os.fdopen(fd, "wb") as stream:
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, target)
            try:
                _fsync_directory(target.parent)
            except BaseException:
                if previous_data is not None:
                    _restore_checkpoint(target, previous_data)
                raise
        except BaseException:
            try:
                temporary.unlink(missing_ok=True)
            except OSError:
                pass
            raise
        return target

    def load(
        self, path: Union[str, Path, None] = None
    ) -> TtsJobLifecycleHandle:
        """Load a checkpoint's handle, preserving the original public API."""
        return self.load_checkpoint(path).handle

    def load_checkpoint(
        self, path: Union[str, Path, None] = None
    ) -> TtsJobLifecycleCheckpoint:
        """Load the complete checkpoint, including persisted artifact intent."""
        target = self._target(path)
        try:
            if not stat.S_ISREG(target.lstat().st_mode):
                raise OSError("checkpoint is not a regular file")
            with target.open("rb") as stream:
                data = stream.read(self.max_size + 1)
        except (OSError, ValueError) as error:
            raise TtsJobLifecycleCheckpointError("checkpoint cannot be read") from error
        if len(data) > self.max_size:
            raise TtsJobLifecycleCheckpointError("checkpoint exceeds max_size")
        try:
            return _decode_checkpoint(data)
        except (TypeError, ValueError) as error:
            raise TtsJobLifecycleCheckpointError("checkpoint is invalid") from error

    def restore(
        self,
        gateway: SharedIngressGateway,
        path: Union[str, Path, None] = None,
        *,
        now: int,
    ) -> TtsJobLifecycleHandle:
        """Load and revalidate a checkpoint against one exact live TTS instance.

        Loading is deliberately performed before routing so malformed, unknown,
        oversized, or otherwise unreadable checkpoint bytes fail closed without
        consulting the gateway.  A successful route is still usable only when
        its complete registration is the immutable registration pinned by the
        restored handle; this method performs no TTS transport operation.
        """
        handle = self.load(path)
        if not isinstance(gateway, SharedIngressGateway):
            raise TtsJobLifecycleCheckpointError(
                "gateway must be a SharedIngressGateway"
            )
        try:
            outcome = resolve_tts_route(
                gateway.authority,
                build_id=handle.build_id,
                instance_id=handle.instance_id,
                capability_id=handle.capability_id,
                now=now,
            )
        except Exception as error:
            raise TtsJobLifecycleCheckpointError(
                "checkpoint route revalidation failed"
            ) from error
        if getattr(outcome, "kind", None) != TTS_ROUTE_SUCCESS:
            raise TtsJobLifecycleCheckpointError(
                "checkpoint route revalidation failed"
            )
        try:
            registration_matches = outcome.registration == handle.registration
        except Exception as error:
            raise TtsJobLifecycleCheckpointError(
                "checkpoint registration revalidation failed"
            ) from error
        if not registration_matches:
            raise TtsJobLifecycleCheckpointError(
                "checkpoint registration does not match the live TTS instance"
            )
        return handle

    # Keep the operation discoverable under the load-oriented name used by
    # callers that distinguish ordinary loading from restore-time validation.
    load_revalidated = restore

    def inspect(
        self, path: Union[str, Path, None] = None
    ) -> TtsJobLifecycleCheckpointState:
        """Classify and validate the complete checkpoint file family."""
        target = self._target(path)
        retiring, retired = _retirement_paths(target)
        present = []
        for candidate, state in (
            (target, TTS_JOB_LIFECYCLE_CHECKPOINT_ACTIVE),
            (retiring, TTS_JOB_LIFECYCLE_CHECKPOINT_RETIRING),
            (retired, TTS_JOB_LIFECYCLE_CHECKPOINT_RETIRED),
        ):
            try:
                candidate.lstat()
            except FileNotFoundError:
                continue
            except OSError as error:
                raise TtsJobLifecycleCheckpointError(
                    "checkpoint cannot be read"
                ) from error
            # Validate every discovered member, including members that will
            # ultimately make the family conflicting.  This keeps inspection
            # fail-closed for malformed, oversized, symlinked, and otherwise
            # unreadable siblings instead of classifying from directory entry
            # presence alone.
            try:
                checkpoint = _decode_checkpoint(_read_checkpoint(candidate, self.max_size))
            except (OSError, TypeError, ValueError) as error:
                raise TtsJobLifecycleCheckpointError("checkpoint is invalid") from error
            present.append((candidate, state, checkpoint))
        if len(present) > 1:
            raise TtsJobLifecycleCheckpointError(
                "conflicting checkpoint lifecycle state"
            )
        if not present:
            return TtsJobLifecycleCheckpointState(TTS_JOB_LIFECYCLE_CHECKPOINT_ABSENT)
        _, state, checkpoint = present[0]
        return TtsJobLifecycleCheckpointState(
            state, checkpoint.handle, checkpoint.artifact_id, checkpoint.max_bytes
        )

    classify = inspect

    def retire(
        self, handle: TtsJobLifecycleHandle, path: Union[str, Path, None] = None
    ) -> TtsJobLifecycleCheckpointRetirementResult:
        """Acknowledge delivery and durably retire the matching checkpoint."""
        if not isinstance(handle, TtsJobLifecycleHandle):
            raise TypeError("handle must be a TtsJobLifecycleHandle")
        target = self._target(path)
        retiring, retired = _retirement_paths(target)
        try:
            target_info = target.lstat()
        except FileNotFoundError:
            return _resume_retirement(
                target, retiring, retired, handle, self.max_size
            )
        except OSError as error:
            raise TtsJobLifecycleCheckpointError("checkpoint cannot be read") from error
        if not stat.S_ISREG(target_info.st_mode):
            raise TtsJobLifecycleCheckpointError("checkpoint cannot be read")

        try:
            retiring.lstat()
        except FileNotFoundError:
            pass
        except OSError as error:
            raise TtsJobLifecycleCheckpointError(
                "checkpoint retirement state cannot be inspected"
            ) from error
        else:
            raise TtsJobLifecycleCheckpointError(
                "checkpoint retirement is already in progress"
            )
        try:
            retired.lstat()
        except FileNotFoundError:
            pass
        except OSError as error:
            raise TtsJobLifecycleCheckpointError(
                "checkpoint retirement state cannot be inspected"
            ) from error
        else:
            raise TtsJobLifecycleCheckpointError(
                "conflicting checkpoint lifecycle state"
            )

        # Atomically detach the path before validation.  Validation therefore
        # applies to the exact filesystem object that can be retired; a new
        # checkpoint installed at ``target`` after this move is never removed.
        try:
            os.replace(target, retiring)
        except FileNotFoundError:
            return _resume_retirement(
                target, retiring, retired, handle, self.max_size
            )
        except OSError as error:
            raise TtsJobLifecycleCheckpointError(
                "checkpoint cannot be retired"
            ) from error

        try:
            raw = _read_checkpoint(retiring, self.max_size)
        except (OSError, ValueError) as error:
            _restore_retiring_checkpoint(retiring, target)
            raise TtsJobLifecycleCheckpointError("checkpoint cannot be read") from error
        try:
            checkpoint = _decode_checkpoint(raw).handle
            expected = handle.to_json()
        except (TypeError, ValueError) as error:
            _restore_retiring_checkpoint(retiring, target)
            raise TtsJobLifecycleCheckpointError("checkpoint is invalid") from error
        if checkpoint.to_json() != expected:
            _restore_retiring_checkpoint(retiring, target)
            raise TtsJobLifecycleCheckpointError("checkpoint handle identity does not match")

        try:
            # First make the detached active path durable while its bytes are
            # still recoverable, then commit a durable retirement marker.
            _fsync_directory(target.parent)
            _commit_retiring_without_replacing(retiring, retired)
            _fsync_directory(target.parent)
        except BaseException:
            recovery = retiring if retiring.exists() else retired
            if recovery.exists():
                _restore_retiring_checkpoint(recovery, target)
            raise
        return TtsJobLifecycleCheckpointRetirementResult(
            TTS_JOB_LIFECYCLE_CHECKPOINT_NEWLY_RETIRED, target
        )

    acknowledge = retire


def _encode_checkpoint(
    handle: TtsJobLifecycleHandle,
    artifact_id: Optional[str],
    max_bytes: Optional[int],
) -> bytes:
    """Encode a legacy handle or the deterministic artifact-intent form."""
    if (artifact_id is None) != (max_bytes is None):
        raise ValueError("artifact_id and max_bytes must be supplied together")
    if artifact_id is None:
        return handle.to_json()
    if not isinstance(artifact_id, str) or not artifact_id.strip():
        raise ValueError("artifact_id must be a non-empty string")
    if isinstance(max_bytes, bool) or not isinstance(max_bytes, int) or max_bytes <= 0:
        raise ValueError("max_bytes must be a positive integer")
    return json.dumps(
        {"schema_version": _TTS_JOB_LIFECYCLE_ARTIFACT_CHECKPOINT_SCHEMA_VERSION,
         "handle": handle.as_dict(), "artifact_id": artifact_id, "max_bytes": max_bytes},
        ensure_ascii=False, sort_keys=True, separators=(",", ":"),
    ).encode("utf-8")


def _decode_checkpoint(data: bytes) -> TtsJobLifecycleCheckpoint:
    """Strictly decode the original handle-only and new intent forms."""
    try:
        return TtsJobLifecycleCheckpoint(TtsJobLifecycleHandle.from_json(data))
    except (TypeError, ValueError):
        pass
    try:
        value = json.loads(
            data.decode("utf-8"), object_pairs_hook=_reject_duplicate_json_keys
        )
    except (AttributeError, UnicodeDecodeError, json.JSONDecodeError) as error:
        raise ValueError("checkpoint is invalid") from error
    if not isinstance(value, dict):
        raise TypeError("checkpoint must be an object")
    if set(value) != _TTS_JOB_LIFECYCLE_ARTIFACT_CHECKPOINT_FIELDS:
        raise ValueError("checkpoint has missing or unknown fields")
    if (type(value["schema_version"]) is not int or
            value["schema_version"] != _TTS_JOB_LIFECYCLE_ARTIFACT_CHECKPOINT_SCHEMA_VERSION):
        raise ValueError("checkpoint has an unsupported schema version")
    artifact_id, max_bytes = value["artifact_id"], value["max_bytes"]
    if not isinstance(artifact_id, str) or not artifact_id.strip():
        raise ValueError("checkpoint artifact_id must be a non-empty string")
    if isinstance(max_bytes, bool) or not isinstance(max_bytes, int) or max_bytes <= 0:
        raise ValueError("checkpoint max_bytes must be a positive integer")
    return TtsJobLifecycleCheckpoint(
        TtsJobLifecycleHandle.from_dict(value["handle"]), artifact_id, max_bytes
    )


def _reject_duplicate_json_keys(pairs: list[tuple[str, object]]) -> dict[str, object]:
    """Build a JSON object only when every key appears exactly once."""
    value = {}
    for key, item in pairs:
        if key in value:
            raise ValueError("checkpoint contains duplicate JSON keys")
        value[key] = item
    return value


def _fsync_directory(directory: Path) -> None:
    if os.name == "nt":
        return
    descriptor = os.open(directory, os.O_RDONLY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def _read_previous_checkpoint(target: Path, max_size: int) -> Optional[bytes]:
    """Snapshot an existing regular checkpoint for post-replace rollback."""
    try:
        if not stat.S_ISREG(target.lstat().st_mode):
            return None
        with target.open("rb") as stream:
            data = stream.read(max_size + 1)
    except (OSError, ValueError):
        return None
    return data if len(data) <= max_size else None


def _read_checkpoint(target: Path, max_size: int) -> bytes:
    if not stat.S_ISREG(target.lstat().st_mode):
        raise OSError("checkpoint is not a regular file")
    with target.open("rb") as stream:
        data = stream.read(max_size + 1)
    if len(data) > max_size:
        raise ValueError("checkpoint exceeds max_size")
    return data


def _retirement_paths(target: Path) -> tuple[Path, Path]:
    return (
        target.with_name(f".{target.name}.retiring"),
        target.with_name(f".{target.name}.retired"),
    )


def _resume_retirement(
    target: Path,
    retiring: Path,
    retired: Path,
    handle: TtsJobLifecycleHandle,
    max_size: int,
) -> TtsJobLifecycleCheckpointRetirementResult:
    """Resolve one absent active path without guessing about durable state."""
    retired_info = None
    try:
        retired_info = retired.lstat()
    except FileNotFoundError:
        pass
    except OSError as error:
        raise TtsJobLifecycleCheckpointError(
            "checkpoint retirement state cannot be inspected"
        ) from error
    else:
        # A retiring marker alongside a committed tombstone is a conflict,
        # unless both names are the same hard-linked commit left by a process
        # that stopped between the no-clobber link and retiring-name cleanup.
        try:
            retiring_info = retiring.lstat()
        except FileNotFoundError:
            pass
        except OSError as error:
            raise TtsJobLifecycleCheckpointError(
                "checkpoint retirement state cannot be inspected"
            ) from error
        else:
            same_commit = (
                stat.S_ISREG(retiring_info.st_mode)
                and stat.S_ISREG(retired_info.st_mode)
                and retiring_info.st_dev == retired_info.st_dev
                and retiring_info.st_ino != 0
                and retiring_info.st_ino == retired_info.st_ino
            )
            if not same_commit:
                raise TtsJobLifecycleCheckpointError(
                    "conflicting checkpoint lifecycle state"
                )
            _load_matching_retirement_handle(retired, handle, max_size)
            try:
                retiring.unlink()
                _fsync_directory(target.parent)
            except OSError as error:
                raise TtsJobLifecycleCheckpointError(
                    "checkpoint retirement state cannot be committed"
                ) from error
            return TtsJobLifecycleCheckpointRetirementResult(
                TTS_JOB_LIFECYCLE_CHECKPOINT_ALREADY_RETIRED, target
            )

    for candidate, needs_commit in ((retiring, True), (retired, False)):
        try:
            _load_matching_retirement_handle(candidate, handle, max_size)
        except FileNotFoundError:
            continue
        if needs_commit:
            # A hard link is an atomic no-clobber commit: unlike os.replace,
            # it cannot overwrite a tombstone created after the inspection.
            _commit_retiring_without_replacing(retiring, retired)
        # Reassert directory durability even when a previous process already
        # completed the atomic rename but stopped before reporting success.
        _fsync_directory(target.parent)
        return TtsJobLifecycleCheckpointRetirementResult(
            TTS_JOB_LIFECYCLE_CHECKPOINT_ALREADY_RETIRED, target
        )
    return TtsJobLifecycleCheckpointRetirementResult(
        TTS_JOB_LIFECYCLE_CHECKPOINT_ALREADY_RETIRED, target
    )


def _load_matching_retirement_handle(
    candidate: Path,
    handle: TtsJobLifecycleHandle,
    max_size: int,
) -> TtsJobLifecycleHandle:
    try:
        raw = _read_checkpoint(candidate, max_size)
    except FileNotFoundError:
        raise
    except (OSError, ValueError) as error:
        raise TtsJobLifecycleCheckpointError(
            "checkpoint retirement state cannot be read"
        ) from error
    try:
        checkpoint = _decode_checkpoint(raw).handle
        expected = handle.to_json()
    except (TypeError, ValueError) as error:
        raise TtsJobLifecycleCheckpointError(
            "checkpoint retirement state is invalid"
        ) from error
    if checkpoint.to_json() != expected:
        raise TtsJobLifecycleCheckpointError(
            "checkpoint retirement handle identity does not match"
        )
    return checkpoint


def _commit_retiring_without_replacing(retiring: Path, retired: Path) -> None:
    """Commit a retirement marker without clobbering a concurrent tombstone."""
    try:
        os.link(retiring, retired, follow_symlinks=False)
    except FileExistsError as error:
        raise TtsJobLifecycleCheckpointError(
            "conflicting checkpoint lifecycle state"
        ) from error
    except OSError as error:
        raise TtsJobLifecycleCheckpointError(
            "checkpoint retirement state cannot be committed"
        ) from error
    try:
        retiring.unlink()
    except OSError as error:
        raise TtsJobLifecycleCheckpointError(
            "checkpoint retirement state cannot be committed"
        ) from error


def _restore_retiring_checkpoint(source: Path, target: Path) -> None:
    """Restore without overwriting a concurrently installed checkpoint.

    The recovery name remains intact until the target link and its directory
    entry are durable.  If any step fails, at least one complete copy remains.
    """
    try:
        os.link(source, target, follow_symlinks=False)
        _fsync_directory(target.parent)
    except BaseException as error:
        raise TtsJobLifecycleCheckpointError(
            f"checkpoint is preserved at {source} but could not be restored"
        ) from error
    try:
        source.unlink()
        _fsync_directory(target.parent)
    except BaseException as error:
        raise TtsJobLifecycleCheckpointError(
            f"checkpoint was restored but recovery cleanup failed at {source}"
        ) from error


def _restore_checkpoint(target: Path, data: bytes) -> None:
    """Restore the last valid checkpoint after a directory-sync failure."""
    fd, temporary_name = tempfile.mkstemp(
        prefix=f".{target.name}.restore.", suffix=".tmp", dir=str(target.parent)
    )
    temporary = Path(temporary_name)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, target)
    except BaseException:
        try:
            temporary.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def save_tts_job_lifecycle_checkpoint(
    handle: TtsJobLifecycleHandle,
    path: Union[str, Path],
    *,
    max_size: int,
    artifact_id: Optional[str] = None,
    max_bytes: Optional[int] = None,
) -> Path:
    return TtsJobLifecycleCheckpointStore(path, max_size=max_size).save(
        handle, artifact_id=artifact_id, max_bytes=max_bytes
    )


def load_tts_job_lifecycle_checkpoint(
    path: Union[str, Path], *, max_size: int
) -> TtsJobLifecycleHandle:
    return TtsJobLifecycleCheckpointStore(path, max_size=max_size).load()


def retire_tts_job_lifecycle_checkpoint(
    handle: TtsJobLifecycleHandle, path: Union[str, Path], *, max_size: int
) -> TtsJobLifecycleCheckpointRetirementResult:
    return TtsJobLifecycleCheckpointStore(path, max_size=max_size).retire(handle)


acknowledge_tts_job_lifecycle_checkpoint = retire_tts_job_lifecycle_checkpoint


__all__ = [
    "TtsJobLifecycleCheckpointError",
    "TtsJobLifecycleCheckpoint",
    "TtsJobLifecycleCheckpointRetirementResult",
    "TtsJobLifecycleCheckpointStore",
    "TTS_JOB_LIFECYCLE_CHECKPOINT_NEWLY_RETIRED",
    "TTS_JOB_LIFECYCLE_CHECKPOINT_ALREADY_RETIRED",
    "TTS_JOB_LIFECYCLE_CHECKPOINT_ABSENT",
    "TTS_JOB_LIFECYCLE_CHECKPOINT_ACTIVE",
    "TTS_JOB_LIFECYCLE_CHECKPOINT_RETIRING",
    "TTS_JOB_LIFECYCLE_CHECKPOINT_RETIRED",
    "TtsJobLifecycleCheckpointState",
    "acknowledge_tts_job_lifecycle_checkpoint",
    "load_tts_job_lifecycle_checkpoint",
    "retire_tts_job_lifecycle_checkpoint",
    "save_tts_job_lifecycle_checkpoint",
]
