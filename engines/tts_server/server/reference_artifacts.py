"""Bounded, job-owned staging for ordered TTS reference artifacts.

This module deliberately has no model, network, FastAPI, or process imports.
The private gateway streams already-authorized multipart files through it and
the VibeVoice worker revalidates the durable copies before inference.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import stat
import threading
from collections import OrderedDict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, BinaryIO

from text_utils import (
    MAX_TTS_REFERENCE_ARTIFACTS,
    MAX_TTS_REFERENCE_ARTIFACT_BYTES,
    MAX_TTS_REFERENCE_ARTIFACT_TOTAL_BYTES,
)


REFERENCE_DIRECTORY_NAME = "references"
REFERENCE_DESCRIPTOR_SCHEMA_VERSION = 1
REFERENCE_STREAM_CHUNK_BYTES = 1024 * 1024
MAX_REFERENCE_JOB_MANIFEST_BYTES = 2 * 1024 * 1024
MAX_REFERENCE_VERIFICATION_CACHE_ENTRIES = 128
MAX_PREPARED_REFERENCE_CACHE_ENTRIES = 32
PREPARED_REFERENCE_DIRECTORY_NAME = ".prepared-references"

_ARTIFACT_ID = re.compile(r"^sha256:([0-9a-f]{64})$")
_JOB_ID = re.compile(r"^[A-Za-z0-9._:-]{1,160}$")
_STORAGE_NAME = re.compile(
    r"^reference-(0[1-4])-([0-9a-f]{24})\.(flac|wav)$"
)
_AUDIO_TYPES = {
    "audio/flac": ".flac",
    "audio/wav": ".wav",
    "audio/x-wav": ".wav",
}


class ReferenceArtifactError(RuntimeError):
    """An ordered reference could not be staged or revalidated safely."""


@dataclass(frozen=True)
class OrderedReferenceUpload:
    artifact_id: str
    media_type: str
    size_bytes: int
    filename: str
    stream: BinaryIO


def reference_storage_name(slot: int, artifact_id: str, media_type: str) -> str:
    if isinstance(slot, bool) or not isinstance(slot, int) or not 1 <= slot <= 4:
        raise ReferenceArtifactError("reference slot is outside its bound")
    match = _ARTIFACT_ID.fullmatch(artifact_id) if isinstance(artifact_id, str) else None
    extension = _AUDIO_TYPES.get(media_type)
    if match is None or extension is None:
        raise ReferenceArtifactError("reference artifact identity or media type is invalid")
    return f"reference-{slot:02d}-{match.group(1)[:24]}{extension}"


def _media_signature(prefix: bytes, media_type: str) -> bool:
    checks = {
        "audio/flac": lambda data: data.startswith(b"fLaC"),
        "audio/mpeg": lambda data: (
            data.startswith(b"ID3")
            or data[:2] in {b"\xff\xfb", b"\xff\xf3", b"\xff\xf2"}
        ),
        "audio/ogg": lambda data: data.startswith(b"OggS"),
        "audio/wav": lambda data: (
            data.startswith(b"RIFF") and data[8:12] == b"WAVE"
        ),
        "audio/x-wav": lambda data: (
            data.startswith(b"RIFF") and data[8:12] == b"WAVE"
        ),
        "audio/mp4": lambda data: len(data) >= 12 and data[4:8] == b"ftyp",
    }
    check = checks.get(media_type)
    return check is not None and check(prefix)


def _real_directory(path: Path, label: str) -> Path:
    try:
        mode = path.lstat().st_mode
    except FileNotFoundError as exc:
        raise ReferenceArtifactError(f"{label} is missing") from exc
    if stat.S_ISLNK(mode) or not stat.S_ISDIR(mode):
        raise ReferenceArtifactError(f"{label} must be a real directory")
    return path.resolve(strict=True)


def _fsync_directory(path: Path) -> None:
    if os.name == "nt":
        return
    descriptor = os.open(path, os.O_RDONLY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def _validate_job_location(job_dir: Path, jobs_root: Path) -> tuple[Path, Path]:
    root = _real_directory(Path(jobs_root), "TTS job root")
    candidate = Path(job_dir)
    if candidate.parent.resolve(strict=True) != root:
        raise ReferenceArtifactError("reference job is outside the TTS job root")
    if not candidate.name.startswith("temp_") or candidate.name in {".", ".."}:
        raise ReferenceArtifactError("reference job name is invalid")
    return root, candidate


def _safe_remove_uncommitted(job_dir: Path, jobs_root: Path) -> None:
    _root, candidate = _validate_job_location(job_dir, jobs_root)
    try:
        mode = candidate.lstat().st_mode
    except FileNotFoundError:
        return
    if stat.S_ISLNK(mode) or not stat.S_ISDIR(mode):
        raise ReferenceArtifactError("uncommitted reference job is not a real directory")
    shutil.rmtree(candidate)
    _fsync_directory(candidate.parent)


def cleanup_uncommitted_reference_job(job_dir: Path, jobs_root: Path) -> None:
    """Remove only one exact, uncommitted temporary job directory."""

    _safe_remove_uncommitted(Path(job_dir), Path(jobs_root))


def _validate_upload(upload: OrderedReferenceUpload, slot: int) -> tuple[str, str]:
    if not isinstance(upload, OrderedReferenceUpload):
        raise ReferenceArtifactError("reference upload contract is invalid")
    match = (
        _ARTIFACT_ID.fullmatch(upload.artifact_id)
        if isinstance(upload.artifact_id, str)
        else None
    )
    if match is None:
        raise ReferenceArtifactError("reference artifact identity is invalid")
    if upload.media_type not in _AUDIO_TYPES:
        raise ReferenceArtifactError("reference artifact media type is unsupported")
    if (
        isinstance(upload.size_bytes, bool)
        or not isinstance(upload.size_bytes, int)
        or not 1 <= upload.size_bytes <= MAX_TTS_REFERENCE_ARTIFACT_BYTES
    ):
        raise ReferenceArtifactError("reference artifact exceeds its byte limit")
    if not callable(getattr(upload.stream, "read", None)):
        raise ReferenceArtifactError("reference artifact stream is unreadable")
    expected_filename = f"artifact-{match.group(1)[:24]}{_AUDIO_TYPES[upload.media_type]}"
    if upload.filename != expected_filename:
        raise ReferenceArtifactError("reference artifact filename is not canonical")
    return match.group(1), reference_storage_name(slot, upload.artifact_id, upload.media_type)


def stage_ordered_reference_artifacts(
    job_dir: Path,
    jobs_root: Path,
    uploads: Sequence[OrderedReferenceUpload],
) -> tuple[dict[str, Any], ...]:
    """Stream one-to-four references into a new job-owned directory."""

    ordered = tuple(uploads)
    if not 1 <= len(ordered) <= MAX_TTS_REFERENCE_ARTIFACTS:
        raise ReferenceArtifactError("ordered references must contain one to four files")
    for slot, upload in enumerate(ordered, start=1):
        _validate_upload(upload, slot)
    total_declared = sum(item.size_bytes for item in ordered)
    if total_declared > MAX_TTS_REFERENCE_ARTIFACT_TOTAL_BYTES:
        raise ReferenceArtifactError("ordered references exceed their aggregate byte limit")

    _root, candidate = _validate_job_location(Path(job_dir), Path(jobs_root))
    if candidate.exists() or candidate.is_symlink():
        raise ReferenceArtifactError("reference job directory already exists")

    created = False
    try:
        candidate.mkdir(mode=0o700)
        created = True
        references_dir = candidate / REFERENCE_DIRECTORY_NAME
        references_dir.mkdir(mode=0o700)
        descriptors: list[dict[str, Any]] = []
        observed_total = 0
        for slot, upload in enumerate(ordered, start=1):
            expected_sha256, storage_name = _validate_upload(upload, slot)
            temporary = references_dir / f".{storage_name}.part"
            target = references_dir / storage_name
            digest = hashlib.sha256()
            observed = 0
            prefix = bytearray()
            with temporary.open("xb") as output:
                while True:
                    chunk = upload.stream.read(REFERENCE_STREAM_CHUNK_BYTES)
                    if not chunk:
                        break
                    if not isinstance(chunk, bytes):
                        raise ReferenceArtifactError(
                            "reference artifact stream yielded non-bytes"
                        )
                    observed += len(chunk)
                    observed_total += len(chunk)
                    if (
                        observed > upload.size_bytes
                        or observed > MAX_TTS_REFERENCE_ARTIFACT_BYTES
                        or observed_total > MAX_TTS_REFERENCE_ARTIFACT_TOTAL_BYTES
                    ):
                        raise ReferenceArtifactError(
                            "reference artifact stream exceeded its declared bound"
                        )
                    if len(prefix) < 16:
                        prefix.extend(chunk[: 16 - len(prefix)])
                    digest.update(chunk)
                    output.write(chunk)
                output.flush()
                os.fsync(output.fileno())
            if observed != upload.size_bytes or digest.hexdigest() != expected_sha256:
                raise ReferenceArtifactError(
                    "reference artifact content disagrees with its immutable manifest"
                )
            if not _media_signature(bytes(prefix), upload.media_type):
                raise ReferenceArtifactError(
                    "reference artifact signature disagrees with its media type"
                )
            os.replace(temporary, target)
            mode = target.lstat().st_mode
            if stat.S_ISLNK(mode) or not stat.S_ISREG(mode):
                raise ReferenceArtifactError(
                    "staged reference artifact is not a regular file"
                )
            if target.stat().st_nlink != 1:
                raise ReferenceArtifactError("staged reference artifact must not be linked")
            if os.name != "nt":
                os.chmod(target, 0o600)
            descriptors.append(
                {
                    "schema_version": REFERENCE_DESCRIPTOR_SCHEMA_VERSION,
                    "slot": slot,
                    "artifact_id": upload.artifact_id,
                    "sha256": expected_sha256,
                    "size_bytes": upload.size_bytes,
                    "media_type": upload.media_type,
                    "storage_name": storage_name,
                }
            )
        _fsync_directory(references_dir)
        _fsync_directory(candidate)
        return tuple(descriptors)
    except BaseException as error:
        if created:
            try:
                _safe_remove_uncommitted(candidate, jobs_root)
            except BaseException as cleanup_error:
                cleanup_error.add_note(
                    "ordered-reference staging also failed before cleanup"
                )
                raise cleanup_error from error
        raise


def _normalized_descriptors(
    descriptors: Any,
) -> tuple[dict[str, Any], ...]:
    if isinstance(descriptors, (str, bytes)) or not isinstance(
        descriptors, (list, tuple)
    ):
        raise ReferenceArtifactError("reference artifact descriptors are invalid")
    if not 1 <= len(descriptors) <= MAX_TTS_REFERENCE_ARTIFACTS:
        raise ReferenceArtifactError("reference artifact descriptor count is invalid")
    normalized: list[dict[str, Any]] = []
    expected_keys = {
        "schema_version",
        "slot",
        "artifact_id",
        "sha256",
        "size_bytes",
        "media_type",
        "storage_name",
    }
    for slot, value in enumerate(descriptors, start=1):
        if not isinstance(value, Mapping) or set(value) != expected_keys:
            raise ReferenceArtifactError("reference artifact descriptor shape is invalid")
        row = dict(value)
        artifact_id = row["artifact_id"]
        match = _ARTIFACT_ID.fullmatch(artifact_id) if isinstance(artifact_id, str) else None
        media_type = row["media_type"]
        size = row["size_bytes"]
        if (
            row["schema_version"] != REFERENCE_DESCRIPTOR_SCHEMA_VERSION
            or row["slot"] != slot
            or match is None
            or row["sha256"] != match.group(1)
            or media_type not in _AUDIO_TYPES
            or isinstance(size, bool)
            or not isinstance(size, int)
            or not 1 <= size <= MAX_TTS_REFERENCE_ARTIFACT_BYTES
            or row["storage_name"]
            != reference_storage_name(slot, artifact_id, media_type)
            or _STORAGE_NAME.fullmatch(str(row["storage_name"])) is None
        ):
            raise ReferenceArtifactError("reference artifact descriptor is inconsistent")
        normalized.append(row)
    if sum(row["size_bytes"] for row in normalized) > (
        MAX_TTS_REFERENCE_ARTIFACT_TOTAL_BYTES
    ):
        raise ReferenceArtifactError("reference artifacts exceed their aggregate bound")
    return tuple(normalized)


def _stat_identity(path: Path) -> tuple[int, int, int, int, int, int, int]:
    observed = path.stat()
    return (
        int(observed.st_dev),
        int(observed.st_ino),
        int(observed.st_mode),
        int(observed.st_nlink),
        int(observed.st_size),
        int(observed.st_mtime_ns),
        int(observed.st_ctime_ns),
    )


def _reference_paths_and_stats(
    job_dir: Path,
    descriptors: Any,
    *,
    jobs_root: Path | None = None,
    expected_job_id: str | None = None,
) -> tuple[
    tuple[dict[str, Any], ...],
    tuple[Path, ...],
    tuple[tuple[int, int, int, int, int, int, int], ...],
]:
    """Resolve strict job/file identities without reading artifact bodies."""

    directory = Path(job_dir)
    if jobs_root is not None:
        _root, directory = _validate_job_location(directory, Path(jobs_root))
    resolved_job = _real_directory(directory, "reference job directory")
    references_dir = directory / REFERENCE_DIRECTORY_NAME
    resolved_references = _real_directory(
        references_dir, "reference artifact directory"
    )
    if resolved_references.parent != resolved_job:
        raise ReferenceArtifactError("reference artifact directory escaped its job")

    if expected_job_id is not None:
        if not isinstance(expected_job_id, str) or _JOB_ID.fullmatch(
            expected_job_id
        ) is None:
            raise ReferenceArtifactError("reference job identity is invalid")
        job_file = directory / "job.json"
        try:
            observed_job = job_file.lstat()
        except FileNotFoundError as exc:
            raise ReferenceArtifactError("reference job manifest is missing") from exc
        if stat.S_ISLNK(observed_job.st_mode) or not stat.S_ISREG(
            observed_job.st_mode
        ):
            raise ReferenceArtifactError("reference job manifest is not a regular file")
        resolved_job_file = job_file.resolve(strict=True)
        if resolved_job_file.parent != resolved_job:
            raise ReferenceArtifactError("reference job manifest escaped its job")
        job_identity = _stat_identity(resolved_job_file)
        if job_identity[3] != 1:
            raise ReferenceArtifactError("reference job manifest must not be linked")
        if not 1 <= job_identity[4] <= MAX_REFERENCE_JOB_MANIFEST_BYTES:
            raise ReferenceArtifactError("reference job manifest exceeds its byte limit")
        try:
            with resolved_job_file.open("rb") as stream:
                encoded_job = stream.read(MAX_REFERENCE_JOB_MANIFEST_BYTES + 1)
            if len(encoded_job) > MAX_REFERENCE_JOB_MANIFEST_BYTES:
                raise ReferenceArtifactError(
                    "reference job manifest exceeds its byte limit"
                )
            if _stat_identity(resolved_job_file) != job_identity:
                raise ReferenceArtifactError(
                    "reference job manifest changed during validation"
                )
            job = json.loads(encoded_job.decode("utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError) as exc:
            raise ReferenceArtifactError("reference job manifest is invalid") from exc
        if not isinstance(job, Mapping) or job.get("job_id") != expected_job_id:
            raise ReferenceArtifactError("reference job identity does not match")

    normalized = _normalized_descriptors(descriptors)
    paths: list[Path] = []
    identities: list[tuple[int, int, int, int, int, int, int]] = []
    for row in normalized:
        target = references_dir / row["storage_name"]
        try:
            observed = target.lstat()
        except FileNotFoundError as exc:
            raise ReferenceArtifactError("reference artifact file is missing") from exc
        if stat.S_ISLNK(observed.st_mode) or not stat.S_ISREG(observed.st_mode):
            raise ReferenceArtifactError("reference artifact must be a regular file")
        if observed.st_nlink != 1:
            raise ReferenceArtifactError("reference artifact must not be linked")
        resolved = target.resolve(strict=True)
        if resolved.parent != resolved_references:
            raise ReferenceArtifactError("reference artifact escaped its job directory")
        identity = _stat_identity(resolved)
        if identity[3] != 1:
            raise ReferenceArtifactError("reference artifact must not be linked")
        if identity[4] != row["size_bytes"]:
            raise ReferenceArtifactError("reference artifact size changed")
        paths.append(resolved)
        identities.append(identity)
    return normalized, tuple(paths), tuple(identities)


def _hash_reference_file(path: Path) -> tuple[str, bytes]:
    digest = hashlib.sha256()
    prefix = bytearray()
    with path.open("rb") as stream:
        while True:
            chunk = stream.read(REFERENCE_STREAM_CHUNK_BYTES)
            if not chunk:
                break
            if len(prefix) < 16:
                prefix.extend(chunk[: 16 - len(prefix)])
            digest.update(chunk)
    return digest.hexdigest(), bytes(prefix)


def _verify_reference_bodies(
    descriptors: Sequence[Mapping[str, Any]],
    paths: Sequence[Path],
    identities: Sequence[tuple[int, int, int, int, int, int, int]],
) -> None:
    for row, resolved, identity in zip(
        descriptors, paths, identities, strict=True
    ):
        digest, prefix = _hash_reference_file(resolved)
        if _stat_identity(resolved) != identity:
            raise ReferenceArtifactError("reference artifact changed during validation")
        if digest != row["sha256"]:
            raise ReferenceArtifactError("reference artifact digest changed")
        if not _media_signature(prefix, str(row["media_type"])):
            raise ReferenceArtifactError("reference artifact signature changed")


def resolve_job_reference_artifacts(
    job_dir: Path,
    descriptors: Any,
    *,
    jobs_root: Path | None = None,
    expected_job_id: str | None = None,
) -> tuple[Path, ...]:
    """Fully revalidate durable job-owned references and return private paths."""

    normalized, paths, identities = _reference_paths_and_stats(
        job_dir,
        descriptors,
        jobs_root=jobs_root,
        expected_job_id=expected_job_id,
    )
    _verify_reference_bodies(normalized, paths, identities)
    return paths


@dataclass(frozen=True)
class _ReferenceVerificationEntry:
    paths: tuple[Path, ...]
    stat_identities: tuple[tuple[int, int, int, int, int, int, int], ...]


class ReferenceVerificationCache:
    """Bounded worker-local proof cache for immutable job references."""

    def __init__(self, *, maximum_entries: int = MAX_REFERENCE_VERIFICATION_CACHE_ENTRIES):
        if (
            isinstance(maximum_entries, bool)
            or not isinstance(maximum_entries, int)
            or not 1 <= maximum_entries <= MAX_REFERENCE_VERIFICATION_CACHE_ENTRIES
        ):
            raise ValueError("reference verification cache bound is invalid")
        self.maximum_entries = maximum_entries
        self._entries: OrderedDict[
            tuple[str, str], _ReferenceVerificationEntry
        ] = OrderedDict()
        self._lock = threading.Lock()

    @staticmethod
    def _descriptor_digest(descriptors: Sequence[Mapping[str, Any]]) -> str:
        encoded = json.dumps(
            [dict(row) for row in descriptors],
            ensure_ascii=False,
            allow_nan=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
        return hashlib.sha256(
            b"agent-rocko.tts.vibevoice-reference-descriptors.v1\0" + encoded
        ).hexdigest()

    def resolve(
        self,
        job_dir: Path,
        descriptors: Any,
        *,
        jobs_root: Path,
        expected_job_id: str,
    ) -> tuple[Path, ...]:
        normalized, paths, identities = _reference_paths_and_stats(
            job_dir,
            descriptors,
            jobs_root=jobs_root,
            expected_job_id=expected_job_id,
        )
        key = (expected_job_id, self._descriptor_digest(normalized))
        with self._lock:
            existing = self._entries.get(key)
            if (
                existing is not None
                and existing.paths == paths
                and existing.stat_identities == identities
            ):
                self._entries.move_to_end(key)
                return paths

        try:
            _verify_reference_bodies(normalized, paths, identities)
        except BaseException:
            with self._lock:
                self._entries.pop(key, None)
            raise

        entry = _ReferenceVerificationEntry(paths, identities)
        with self._lock:
            self._entries[key] = entry
            self._entries.move_to_end(key)
            while len(self._entries) > self.maximum_entries:
                self._entries.popitem(last=False)
        return paths

    def discard_job(self, job_id: str) -> int:
        if not isinstance(job_id, str) or _JOB_ID.fullmatch(job_id) is None:
            raise ValueError("reference job identity is invalid")
        with self._lock:
            keys = tuple(key for key in self._entries if key[0] == job_id)
            for key in keys:
                self._entries.pop(key, None)
        return len(keys)

    def clear(self) -> None:
        with self._lock:
            self._entries.clear()


@dataclass(frozen=True)
class _PreparedReferenceEntry:
    source_path: Path
    source_identity: tuple[int, int, int, int, int, int, int]
    prepared_path: Path
    prepared_identity: tuple[int, int, int, int, int, int, int]
    was_trimmed: bool


class PreparedReferenceCache:
    """Bounded job-owned VibeVoice preparation cache with exact invalidation."""

    def __init__(self, *, maximum_entries: int = MAX_PREPARED_REFERENCE_CACHE_ENTRIES):
        if (
            isinstance(maximum_entries, bool)
            or not isinstance(maximum_entries, int)
            or not MAX_TTS_REFERENCE_ARTIFACTS
            <= maximum_entries
            <= MAX_PREPARED_REFERENCE_CACHE_ENTRIES
        ):
            raise ValueError("prepared reference cache bound is invalid")
        self.maximum_entries = maximum_entries
        self._entries: OrderedDict[
            tuple[str, str, int], _PreparedReferenceEntry
        ] = OrderedDict()
        self._lock = threading.Lock()

    @staticmethod
    def _remove_entry(entry: _PreparedReferenceEntry) -> None:
        if not entry.was_trimmed:
            return
        try:
            entry.prepared_path.unlink(missing_ok=True)
        except OSError:
            pass
        for directory in (entry.prepared_path.parent, entry.prepared_path.parent.parent):
            try:
                directory.rmdir()
            except OSError:
                break

    @staticmethod
    def _validated_source(source: Path, references_root: Path) -> tuple[
        Path, tuple[int, int, int, int, int, int, int]
    ]:
        try:
            observed = source.lstat()
            resolved = source.resolve(strict=True)
        except (OSError, RuntimeError, ValueError) as exc:
            raise ReferenceArtifactError("reference artifact file is missing") from exc
        if (
            stat.S_ISLNK(observed.st_mode)
            or not stat.S_ISREG(observed.st_mode)
            or observed.st_nlink != 1
            or resolved.parent != references_root
        ):
            raise ReferenceArtifactError("reference artifact is outside its job")
        identity = _stat_identity(resolved)
        if identity[3] != 1:
            raise ReferenceArtifactError("reference artifact must not be linked")
        return resolved, identity

    @staticmethod
    def _prepared_identity(path: Path, prepared_root: Path) -> tuple[
        Path, tuple[int, int, int, int, int, int, int]
    ]:
        try:
            observed = path.lstat()
            resolved = path.resolve(strict=True)
        except (OSError, RuntimeError, ValueError) as exc:
            raise ReferenceArtifactError("prepared reference is missing") from exc
        if (
            stat.S_ISLNK(observed.st_mode)
            or not stat.S_ISREG(observed.st_mode)
            or observed.st_nlink != 1
            or resolved.parent != prepared_root
        ):
            raise ReferenceArtifactError("prepared reference is outside its job")
        identity = _stat_identity(resolved)
        if identity[3] != 1 or identity[4] <= 0:
            raise ReferenceArtifactError("prepared reference is invalid")
        return resolved, identity

    def prepare(
        self,
        job_dir: Path,
        sources: Sequence[Path],
        *,
        jobs_root: Path,
        expected_job_id: str,
        max_seconds: float,
        prepare_one: Any,
    ) -> tuple[Path, ...]:
        """Prepare all ordered sources, rolling back this call on any failure."""

        if not isinstance(expected_job_id, str) or _JOB_ID.fullmatch(
            expected_job_id
        ) is None:
            raise ReferenceArtifactError("reference job identity is invalid")
        _jobs_root, resolved_job = _validate_job_location(
            Path(job_dir), Path(jobs_root)
        )
        resolved_job = _real_directory(resolved_job, "reference job directory")
        references_root = _real_directory(
            resolved_job / REFERENCE_DIRECTORY_NAME,
            "reference artifact directory",
        )
        prepared_root = resolved_job / PREPARED_REFERENCE_DIRECTORY_NAME / (
            f"worker-{os.getpid()}"
        )
        prepared_root.mkdir(parents=True, exist_ok=True)
        prepared_root = _real_directory(prepared_root, "prepared reference directory")
        duration_ms = int(round(float(max_seconds) * 1000))
        created_keys: list[tuple[str, str, int]] = []
        output: list[Path] = []
        with self._lock:
            try:
                for source in sources:
                    resolved_source, source_identity = self._validated_source(
                        Path(source), references_root
                    )
                    key = (expected_job_id, str(resolved_source), duration_ms)
                    existing = self._entries.get(key)
                    if existing is not None:
                        valid = existing.source_identity == source_identity
                        if valid and existing.was_trimmed:
                            try:
                                prepared_path, prepared_identity = (
                                    self._prepared_identity(
                                        existing.prepared_path, prepared_root
                                    )
                                )
                                valid = (
                                    prepared_path == existing.prepared_path
                                    and prepared_identity == existing.prepared_identity
                                )
                            except ReferenceArtifactError:
                                valid = False
                        if valid:
                            self._entries.move_to_end(key)
                            output.append(existing.prepared_path)
                            continue
                        self._entries.pop(key, None)
                        self._remove_entry(existing)

                    name_digest = hashlib.sha256(
                        (
                            "agent-rocko.tts.vibevoice-prepared-reference.v1\0"
                            f"{expected_job_id}\0{resolved_source.name}\0{duration_ms}"
                        ).encode("utf-8")
                    ).hexdigest()
                    destination = prepared_root / f"prepared-{name_digest[:32]}.wav"
                    try:
                        destination.unlink(missing_ok=True)
                    except OSError as exc:
                        raise ReferenceArtifactError(
                            "prepared reference destination is unavailable"
                        ) from exc
                    try:
                        prepared, was_trimmed = prepare_one(
                            resolved_source, destination, max_seconds=max_seconds
                        )
                        if _stat_identity(resolved_source) != source_identity:
                            raise ReferenceArtifactError(
                                "reference artifact changed during preparation"
                            )
                        if was_trimmed:
                            prepared_path, prepared_identity = self._prepared_identity(
                                Path(prepared), prepared_root
                            )
                            if prepared_path != destination.resolve(strict=True):
                                raise ReferenceArtifactError(
                                    "prepared reference identity is inconsistent"
                                )
                        elif Path(prepared).resolve(strict=True) == resolved_source:
                            prepared_path = resolved_source
                            prepared_identity = source_identity
                        else:
                            raise ReferenceArtifactError(
                                "untrimmed reference preparation changed its source"
                            )
                    except BaseException:
                        # Preparation may have completed before a subsequent
                        # source/destination identity check failed.  Remove the
                        # exact deterministic destination on every uncommitted
                        # path so validation failures cannot accumulate PCM.
                        try:
                            destination.unlink(missing_ok=True)
                        except OSError:
                            pass
                        raise
                    entry = _PreparedReferenceEntry(
                        source_path=resolved_source,
                        source_identity=source_identity,
                        prepared_path=prepared_path,
                        prepared_identity=prepared_identity,
                        was_trimmed=bool(was_trimmed),
                    )
                    self._entries[key] = entry
                    self._entries.move_to_end(key)
                    created_keys.append(key)
                    output.append(prepared_path)
                    while len(self._entries) > self.maximum_entries:
                        _evicted_key, evicted = self._entries.popitem(last=False)
                        self._remove_entry(evicted)
            except BaseException:
                for key in reversed(created_keys):
                    created = self._entries.pop(key, None)
                    if created is not None:
                        self._remove_entry(created)
                raise
        return tuple(output)

    def discard_job(self, job_id: str) -> int:
        if not isinstance(job_id, str) or _JOB_ID.fullmatch(job_id) is None:
            raise ValueError("reference job identity is invalid")
        with self._lock:
            keys = tuple(key for key in self._entries if key[0] == job_id)
            for key in keys:
                entry = self._entries.pop(key)
                self._remove_entry(entry)
        return len(keys)

    def clear(self) -> None:
        with self._lock:
            entries = tuple(self._entries.values())
            self._entries.clear()
            for entry in entries:
                self._remove_entry(entry)


__all__ = [
    "OrderedReferenceUpload",
    "REFERENCE_DESCRIPTOR_SCHEMA_VERSION",
    "REFERENCE_DIRECTORY_NAME",
    "PREPARED_REFERENCE_DIRECTORY_NAME",
    "PreparedReferenceCache",
    "ReferenceVerificationCache",
    "ReferenceArtifactError",
    "cleanup_uncommitted_reference_job",
    "reference_storage_name",
    "resolve_job_reference_artifacts",
    "stage_ordered_reference_artifacts",
]
