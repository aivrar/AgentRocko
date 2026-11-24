"""Crash-safe, idempotent publication of one TTS artifact."""

from __future__ import annotations

import hashlib
import json
import os
import stat
import tempfile
from pathlib import Path
from typing import Any, Optional, Union

from .tts_job_lifecycle import TtsJobLifecycleHandle

TTS_ARTIFACT_DELIVERY_RECEIPT_SCHEMA_VERSION = 1
TTS_ARTIFACT_DELIVERY_MAX_RECEIPT_BYTES = 16 * 1024


class TtsArtifactDeliveryError(ValueError):
    """Raised when an artifact pair cannot be published without ambiguity."""


def _fault_point(_name: str) -> None:
    """Deterministic test seam; production deliberately does nothing here."""


def _directory_sync(path: Path) -> None:
    if os.name != "nt":
        fd = os.open(path, os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


def _read_regular(path: Path, limit: int) -> Optional[bytes]:
    """Read one bounded regular file, distinguish absence, reject every alias."""
    try:
        info = path.lstat()
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as error:
        raise TtsArtifactDeliveryError(f"delivery path cannot be inspected: {path}") from error
    if not stat.S_ISREG(info.st_mode):
        raise TtsArtifactDeliveryError(f"delivery path is not a regular file: {path}")
    try:
        with path.open("rb") as stream:
            value = stream.read(limit + 1)
    except (OSError, ValueError) as error:
        raise TtsArtifactDeliveryError(f"delivery path cannot be read: {path}") from error
    if len(value) > limit:
        raise TtsArtifactDeliveryError(f"delivery path exceeds its size limit: {path}")
    return value


def _has_symlink_component(path: Path) -> bool:
    """Return true when any existing target or parent component is a symlink."""
    current = path.absolute()
    while True:
        try:
            if stat.S_ISLNK(current.lstat().st_mode):
                return True
        except FileNotFoundError:
            pass
        except (OSError, ValueError) as error:
            raise TtsArtifactDeliveryError(f"delivery path cannot be inspected: {path}") from error
        if current.parent == current:
            return False
        current = current.parent


def _validated_paths(
    artifact_path: Union[str, Path], receipt_path: Union[str, Path]
) -> tuple[Path, Path]:
    if not isinstance(artifact_path, (str, Path)) or not isinstance(receipt_path, (str, Path)):
        raise TypeError("artifact_path and receipt_path must be strings or Paths")
    if isinstance(artifact_path, str) and not artifact_path.strip():
        raise TtsArtifactDeliveryError("artifact_path must not be empty")
    if isinstance(receipt_path, str) and not receipt_path.strip():
        raise TtsArtifactDeliveryError("receipt_path must not be empty")
    artifact, receipt = Path(artifact_path), Path(receipt_path)
    if artifact == receipt:
        raise TtsArtifactDeliveryError("artifact and receipt paths must be distinct")
    if _has_symlink_component(artifact) or _has_symlink_component(receipt):
        raise TtsArtifactDeliveryError("artifact delivery paths must not contain symlinks")
    try:
        if artifact.resolve(strict=False) == receipt.resolve(strict=False):
            raise TtsArtifactDeliveryError("artifact and receipt paths resolve to the same path")
        if artifact.exists() and receipt.exists() and os.path.samefile(artifact, receipt):
            raise TtsArtifactDeliveryError("artifact and receipt paths identify the same file")
    except TtsArtifactDeliveryError:
        raise
    except (OSError, ValueError) as error:
        raise TtsArtifactDeliveryError("artifact delivery paths cannot be resolved") from error
    return artifact, receipt


def validate_tts_artifact_delivery_target(
    artifact_path: Union[str, Path],
    receipt_path: Union[str, Path],
    checkpoint_store: Any,
    max_bytes: int,
    *,
    require_empty: bool = False,
) -> tuple[Path, Path]:
    """Validate a durable-delivery request before any remote job is submitted."""
    if checkpoint_store is None:
        raise TtsArtifactDeliveryError("checkpoint_store is required for artifact delivery")
    if not callable(getattr(checkpoint_store, "save", None)) or not callable(
        getattr(checkpoint_store, "retire", None)
    ):
        raise TypeError("checkpoint_store must provide save and retire")
    if hasattr(checkpoint_store, "path") and checkpoint_store.path is None:
        raise TtsArtifactDeliveryError("checkpoint_store must be bound to a path")
    artifact, receipt = _validated_paths(artifact_path, receipt_path)
    artifact_data = _read_regular(artifact, max_bytes)
    receipt_data = _read_regular(receipt, TTS_ARTIFACT_DELIVERY_MAX_RECEIPT_BYTES)
    stages = _stage_candidates(artifact) + _stage_candidates(receipt)
    if require_empty and (
        artifact_data is not None or receipt_data is not None or stages
    ):
        raise TtsArtifactDeliveryError(
            "fresh artifact delivery paths must not contain prior evidence"
        )
    return artifact, receipt


def _check_staged(path: Path, expected: bytes, limit: int) -> None:
    """Reject a leftover stage that belongs to a different commit."""
    if not path.parent.exists():
        return
    try:
        candidates = _stage_candidates(path)
    except OSError as error:
        raise TtsArtifactDeliveryError("staged artifact delivery cannot be inspected") from error
    for candidate in candidates:
        if _read_regular(candidate, limit) != expected:
            raise TtsArtifactDeliveryError("staged artifact delivery contains differing content")


def _stage_candidates(path: Path) -> tuple[Path, ...]:
    if not path.parent.exists():
        return ()
    try:
        prefix, suffix = f".{path.name}.", ".stage"
        return tuple(sorted(
            candidate
            for candidate in path.parent.glob(f".{path.name}.*.stage")
            if candidate.name.startswith(prefix)
            and candidate.name.endswith(suffix)
            and (token := candidate.name[len(prefix):-len(suffix)])
            and "." not in token
        ))
    except OSError as error:
        raise TtsArtifactDeliveryError("staged artifact delivery cannot be inspected") from error


def _consistent_stage_bytes(path: Path, limit: int) -> tuple[Optional[bytes], tuple[Path, ...]]:
    candidates = _stage_candidates(path)
    selected: Optional[bytes] = None
    for candidate in candidates:
        value = _read_regular(candidate, limit)
        if value is None:
            raise TtsArtifactDeliveryError("staged artifact delivery disappeared during inspection")
        if selected is None:
            selected = value
        elif selected != value:
            raise TtsArtifactDeliveryError("staged artifact delivery contains differing content")
    return selected, candidates


def _normalize_content_type(content_type: object) -> str:
    if not isinstance(content_type, str):
        raise TtsArtifactDeliveryError("content_type must be a media type")
    normalized = content_type.strip().split(";", 1)[0].strip()
    type_group, separator, type_name = normalized.partition("/")
    if separator != "/" or not type_group.strip() or not type_name.strip():
        raise TtsArtifactDeliveryError("content_type must be a media type")
    return normalized


def _receipt(handle: TtsJobLifecycleHandle, artifact_id: str, data: bytes, content_type: str) -> bytes:
    content_type = _normalize_content_type(content_type)
    value = {
        "schema_version": TTS_ARTIFACT_DELIVERY_RECEIPT_SCHEMA_VERSION,
        "build_id": handle.build_id,
        "instance_id": handle.instance_id,
        "capability_id": handle.capability_id,
        "model": handle.model,
        "job_id": handle.job_id,
        "registration": handle.as_dict()["registration"],
        "artifact_id": artifact_id,
        "byte_size": len(data),
        "content_type": content_type,
        "sha256": hashlib.sha256(data).hexdigest().lower(),
    }
    encoded = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    if len(encoded) > TTS_ARTIFACT_DELIVERY_MAX_RECEIPT_BYTES:
        raise TtsArtifactDeliveryError("artifact delivery receipt exceeds its size limit")
    return encoded


def _pair_matches(
    handle: TtsJobLifecycleHandle,
    artifact_id: str,
    artifact: Path,
    receipt: Path,
    max_bytes: int,
    content_type: Optional[str],
) -> bool:
    try:
        data = _read_regular(artifact, max_bytes)
        receipt_raw = _read_regular(receipt, TTS_ARTIFACT_DELIVERY_MAX_RECEIPT_BYTES)
    except TtsArtifactDeliveryError:
        return False
    if data is None or receipt_raw is None:
        return False
    try:
        value = json.loads(receipt_raw)
        expected = json.loads(_receipt(handle, artifact_id, data, value["content_type"]))
    except (KeyError, TypeError, ValueError, UnicodeDecodeError):
        return False
    if content_type is not None and value.get("content_type") != content_type:
        return False
    return value == expected


def verify_tts_artifact_delivery(
    handle: TtsJobLifecycleHandle,
    artifact_id: str,
    artifact_path: Union[str, Path],
    receipt_path: Union[str, Path],
    max_bytes: int,
    content_type: Optional[str] = None,
) -> bool:
    """Verify a complete pair without changing either file."""
    if not isinstance(handle, TtsJobLifecycleHandle) or not isinstance(artifact_id, str) or not artifact_id.strip():
        return False
    if isinstance(max_bytes, bool) or not isinstance(max_bytes, int) or max_bytes <= 0:
        return False
    try:
        artifact, receipt = _validated_paths(artifact_path, receipt_path)
    except (TypeError, TtsArtifactDeliveryError):
        return False
    return _pair_matches(handle, artifact_id, artifact, receipt, max_bytes, content_type)


def _write_stage(parent: Path, name: str, data: bytes) -> Path:
    fd, temporary_name = tempfile.mkstemp(prefix=f".{name}.", suffix=".stage", dir=str(parent))
    temporary = Path(temporary_name)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        _directory_sync(parent)
        return temporary
    except BaseException:
        try:
            os.close(fd)
        except OSError:
            pass
        try:
            temporary.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def _publish_without_replacing(stage: Path, target: Path, expected: bytes, limit: int) -> bool:
    """Publish one durable name without ever replacing a concurrent result."""
    existing = _read_regular(target, limit)
    if existing is not None:
        if existing != expected:
            raise TtsArtifactDeliveryError(f"delivery path contains differing content: {target}")
        return False
    try:
        os.link(stage, target, follow_symlinks=False)
    except FileExistsError as error:
        if _read_regular(target, limit) != expected:
            raise TtsArtifactDeliveryError(
                f"delivery path contains differing content: {target}"
            ) from error
        return False
    except OSError as error:
        raise TtsArtifactDeliveryError(f"delivery path cannot be published: {target}") from error
    _directory_sync(target.parent)
    return True


def _cleanup_exact_stages(path: Path, expected: bytes, limit: int) -> None:
    for candidate in _stage_candidates(path):
        if _read_regular(candidate, limit) != expected:
            raise TtsArtifactDeliveryError("staged artifact delivery contains differing content")
        try:
            candidate.unlink()
        except OSError as error:
            raise TtsArtifactDeliveryError("staged artifact delivery cannot be cleaned") from error
    if path.parent.exists():
        _directory_sync(path.parent)


def recover_tts_artifact_delivery(
    handle: TtsJobLifecycleHandle,
    artifact_id: str,
    artifact_path: Union[str, Path],
    receipt_path: Union[str, Path],
    checkpoint_store: Any,
    max_bytes: int,
) -> bool:
    """Recover a complete or durably staged pair without using transport.

    ``False`` means no delivery evidence exists and normal continuation may
    proceed. Any partial, malformed, or conflicting evidence raises instead of
    allowing polling, retrieval, overwrite, or unsafe checkpoint retirement.
    """
    if not isinstance(handle, TtsJobLifecycleHandle):
        raise TypeError("handle must be a TtsJobLifecycleHandle")
    if not isinstance(artifact_id, str) or not artifact_id.strip():
        raise TtsArtifactDeliveryError("artifact_id must be a non-empty string")
    if isinstance(max_bytes, bool) or not isinstance(max_bytes, int) or max_bytes <= 0:
        raise TtsArtifactDeliveryError("max_bytes must be a positive integer")
    if not callable(getattr(checkpoint_store, "retire", None)):
        raise TypeError("checkpoint_store must provide retire")
    if hasattr(checkpoint_store, "path") and checkpoint_store.path is None:
        raise TtsArtifactDeliveryError("checkpoint_store must be bound to a path")

    artifact, receipt = _validated_paths(artifact_path, receipt_path)
    final_artifact = _read_regular(artifact, max_bytes)
    final_receipt = _read_regular(receipt, TTS_ARTIFACT_DELIVERY_MAX_RECEIPT_BYTES)
    staged_artifact, artifact_stages = _consistent_stage_bytes(artifact, max_bytes)
    staged_receipt, receipt_stages = _consistent_stage_bytes(
        receipt, TTS_ARTIFACT_DELIVERY_MAX_RECEIPT_BYTES
    )
    if not any(
        value is not None
        for value in (final_artifact, final_receipt, staged_artifact, staged_receipt)
    ):
        return False
    if final_artifact is not None and staged_artifact is not None and final_artifact != staged_artifact:
        raise TtsArtifactDeliveryError("final and staged artifact content differs")
    if final_receipt is not None and staged_receipt is not None and final_receipt != staged_receipt:
        raise TtsArtifactDeliveryError("final and staged receipt content differs")
    artifact_data = final_artifact if final_artifact is not None else staged_artifact
    receipt_data = final_receipt if final_receipt is not None else staged_receipt
    if artifact_data is None or receipt_data is None:
        raise TtsArtifactDeliveryError("artifact delivery evidence is incomplete")
    try:
        document = json.loads(receipt_data)
        content_type = _normalize_content_type(document["content_type"])
        expected_receipt = _receipt(handle, artifact_id, artifact_data, content_type)
    except (KeyError, TypeError, ValueError, UnicodeDecodeError) as error:
        raise TtsArtifactDeliveryError("artifact delivery receipt is invalid") from error
    if receipt_data != expected_receipt:
        raise TtsArtifactDeliveryError("artifact delivery identity or digest differs")

    if final_artifact is None:
        if not artifact_stages:
            raise TtsArtifactDeliveryError("artifact delivery evidence is incomplete")
        _publish_without_replacing(artifact_stages[0], artifact, artifact_data, max_bytes)
    if final_receipt is None:
        if not receipt_stages:
            raise TtsArtifactDeliveryError("artifact delivery evidence is incomplete")
        _publish_without_replacing(
            receipt_stages[0], receipt, receipt_data,
            TTS_ARTIFACT_DELIVERY_MAX_RECEIPT_BYTES,
        )
    if not _pair_matches(handle, artifact_id, artifact, receipt, max_bytes, content_type):
        raise TtsArtifactDeliveryError("artifact delivery is not durable")
    checkpoint_store.retire(handle)
    _cleanup_exact_stages(artifact, artifact_data, max_bytes)
    _cleanup_exact_stages(receipt, receipt_data, TTS_ARTIFACT_DELIVERY_MAX_RECEIPT_BYTES)
    return True


def commit_tts_artifact_delivery(
    handle: TtsJobLifecycleHandle,
    artifact_id: str,
    artifact_bytes: bytes,
    content_type: str,
    artifact_path: Union[str, Path],
    receipt_path: Union[str, Path],
    checkpoint_store: Any,
    max_bytes: int,
) -> bytes:
    """Publish a durable no-clobber pair, then retire the exact checkpoint."""
    if not isinstance(handle, TtsJobLifecycleHandle):
        raise TypeError("handle must be a TtsJobLifecycleHandle")
    if not isinstance(artifact_id, str) or not artifact_id.strip():
        raise TtsArtifactDeliveryError("artifact_id must be a non-empty string")
    if not isinstance(artifact_bytes, bytes):
        raise TypeError("artifact_bytes must be bytes")
    if isinstance(max_bytes, bool) or not isinstance(max_bytes, int) or max_bytes <= 0 or len(artifact_bytes) > max_bytes:
        raise TtsArtifactDeliveryError("artifact_bytes exceeds max_bytes")
    normalized_type = _normalize_content_type(content_type)
    if not callable(getattr(checkpoint_store, "retire", None)):
        raise TypeError("checkpoint_store must provide retire")
    if hasattr(checkpoint_store, "path") and checkpoint_store.path is None:
        raise TtsArtifactDeliveryError("checkpoint_store must be bound to a path")

    artifact, receipt = _validated_paths(artifact_path, receipt_path)
    receipt_data = _receipt(handle, artifact_id, artifact_bytes, normalized_type)
    _check_staged(artifact, artifact_bytes, max_bytes)
    _check_staged(receipt, receipt_data, TTS_ARTIFACT_DELIVERY_MAX_RECEIPT_BYTES)

    if _pair_matches(handle, artifact_id, artifact, receipt, max_bytes, normalized_type):
        _fault_point("before_retirement")
        checkpoint_store.retire(handle)
        _fault_point("after_retirement")
        return receipt_data

    existing_artifact = _read_regular(artifact, max_bytes)
    existing_receipt = _read_regular(receipt, TTS_ARTIFACT_DELIVERY_MAX_RECEIPT_BYTES)
    if existing_artifact is not None and existing_artifact != artifact_bytes:
        raise TtsArtifactDeliveryError("artifact path contains differing content")
    if existing_receipt is not None and existing_receipt != receipt_data:
        raise TtsArtifactDeliveryError("receipt path contains differing content")

    # Parent creation happens only after all caller values and current state pass.
    artifact.parent.mkdir(parents=True, exist_ok=True)
    receipt.parent.mkdir(parents=True, exist_ok=True)
    artifact, receipt = _validated_paths(artifact, receipt)
    stage_artifact = _write_stage(artifact.parent, artifact.name, artifact_bytes)
    stage_receipt = _write_stage(receipt.parent, receipt.name, receipt_data)
    publication_started = False
    pair_durable = False
    try:
        _fault_point("before_artifact_publish")
        _publish_without_replacing(stage_artifact, artifact, artifact_bytes, max_bytes)
        publication_started = True
        _fault_point("after_artifact_publish")
        _publish_without_replacing(
            stage_receipt, receipt, receipt_data, TTS_ARTIFACT_DELIVERY_MAX_RECEIPT_BYTES
        )
        if not _pair_matches(handle, artifact_id, artifact, receipt, max_bytes, normalized_type):
            raise TtsArtifactDeliveryError("artifact delivery is not durable")
        pair_durable = True
        _fault_point("before_retirement")
        checkpoint_store.retire(handle)
        _fault_point("after_retirement")
        return receipt_data
    finally:
        # Before publication, temporary state is disposable. Once the artifact
        # name is durable, preserve both exact stages until restart recovery can
        # complete the pair without polling or retrieving again. A durable pair
        # no longer needs its stages, even if retirement was interrupted.
        if pair_durable or not publication_started:
            for staged in (stage_artifact, stage_receipt):
                try:
                    staged.unlink(missing_ok=True)
                except OSError:
                    pass


__all__ = [
    "TTS_ARTIFACT_DELIVERY_MAX_RECEIPT_BYTES",
    "TTS_ARTIFACT_DELIVERY_RECEIPT_SCHEMA_VERSION",
    "TtsArtifactDeliveryError",
    "commit_tts_artifact_delivery",
    "recover_tts_artifact_delivery",
    "validate_tts_artifact_delivery_target",
    "verify_tts_artifact_delivery",
]
