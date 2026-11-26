"""Bounded immutable artifacts and read-only repository inspection for H1."""

from __future__ import annotations

import hashlib
import json
import os
import re
import stat
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Any

from .harness_artifact_capacity import HarnessArtifactCapacity, DEFAULT_ARTIFACT_STORE_BYTES, MAX_CHAT_ARTIFACT_BYTES
# INLINE_DATABASE and HarnessArtifactChangedWhileReading live in the inline module and stay importable from here.
from .harness_inline_artifacts import (INLINE_DATABASE, INLINE_LIMIT_BYTES,  # noqa: F401
                                       HarnessArtifactChangedWhileReading, InlineArtifactTable)


MAX_HARNESS_ARTIFACT_BYTES = 2 * 1024 * 1024
MAX_REPOSITORY_INSPECTION_BYTES = 48 * 1024
MAX_REPOSITORY_INSPECTION_FILES = 128
MAX_REPOSITORY_FILE_EXCERPT_BYTES = 4096
MAX_REPOSITORY_HASH_BYTES = 1024 * 1024
# Source278/279: content of at most this size is written as a row in the store's side database (inline.sqlite3)
# instead of a file. Larger rows lost to files 2-3x on cold reads at 4 KiB pages (benchmark 2026-11-07).
INLINE_MAX_BYTES = 12 * 1024
assert INLINE_MAX_BYTES <= INLINE_LIMIT_BYTES
_DIGEST = re.compile("[0-9a-f]{64}")


def _artifact_limit(media_type):
    if media_type == "text/vnd.agent-rocko.large-chat; charset=utf-8":
        return 4 * 1024**2  # One Mi Unicode characters, up to four UTF-8 bytes each.
    # JSON control characters take six bytes each, plus result and tool-receipt metadata.
    return MAX_CHAT_ARTIFACT_BYTES if media_type in (
        "application/vnd.agent-rocko.large-chat-result+json",
        "application/vnd.agent-rocko.large-chat-outcome+json",
    ) else MAX_HARNESS_ARTIFACT_BYTES


def _canonical(artifact: "ImmutableHarnessArtifact") -> bool:
    digest = artifact.sha256
    return (isinstance(digest, str) and _DIGEST.fullmatch(digest) is not None
            and artifact.artifact_id == f"sha256:{digest}"
            and artifact.relative_path == f"blobs/sha256/{digest[:2]}/{digest}"
            and type(artifact.size_bytes) is int and 1 <= artifact.size_bytes <= _artifact_limit(artifact.media_type))

_EXCLUDED_NAMES = frozenset(
    {".git", ".recovery", "__pycache__", ".pytest_cache", ".ruff_cache"}
)


@dataclass(frozen=True)
class ImmutableHarnessArtifact:
    artifact_id: str
    sha256: str
    size_bytes: int
    media_type: str
    relative_path: str

    def as_dict(self) -> dict[str, Any]:
        return {
            "artifact_id": self.artifact_id,
            "sha256": self.sha256,
            "size_bytes": self.size_bytes,
            "media_type": self.media_type,
            "relative_path": self.relative_path,
        }


def _fsync_directory(directory: Path) -> None:
    if os.name == "nt":
        return
    descriptor = os.open(directory, os.O_RDONLY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def _read_artifact_file(target: Path, expected_size: int, media_type=None) -> bytes:
    """Bound allocation even when a blob was replaced or grew after publication."""
    if type(expected_size) is not int or not 1 <= expected_size <= _artifact_limit(media_type):
        raise ValueError("artifact size is outside the supported integrity bound")
    with target.open("rb") as stream:
        observed = os.fstat(stream.fileno())
        if not stat.S_ISREG(observed.st_mode) or observed.st_size != expected_size:
            raise ValueError("artifact size failed integrity verification")
        content = stream.read(expected_size + 1)
    if len(content) != expected_size:
        raise ValueError("artifact size failed integrity verification")
    return content


class ImmutableHarnessArtifactStore:
    """Content-addressed blob store that verifies existing bytes on reuse."""

    def __init__(self, root: str | Path, *, max_bytes: int = DEFAULT_ARTIFACT_STORE_BYTES,
                 read_only: bool = False) -> None:
        self.root = Path(os.path.abspath(os.fspath(root)))
        self.blob_root = self.root / "blobs" / "sha256"
        self.read_only = read_only
        if not read_only:
            self.blob_root.mkdir(parents=True, exist_ok=True, mode=0o700)
        if not stat.S_ISDIR(self.root.lstat().st_mode) or not stat.S_ISDIR(
            self.blob_root.lstat().st_mode
        ) or not stat.S_ISDIR((self.root / "blobs").lstat().st_mode):
            raise ValueError("artifact root must be a real directory")
        if os.name != "nt" and not read_only:
            os.chmod(self.root, 0o700)
            os.chmod(self.root / "blobs", 0o700)
            os.chmod(self.blob_root, 0o700)
        self._inline = InlineArtifactTable(self.root, read_only=read_only)
        self.capacity = None if read_only else HarnessArtifactCapacity(self.root, max_bytes=max_bytes,
                                                                       inline=self._inline)

    def put_text(
        self,
        content: str,
        *,
        media_type: str = "text/plain; charset=utf-8",
    ) -> ImmutableHarnessArtifact:
        if not isinstance(content, str):
            raise TypeError("artifact content must be text")
        return self.put_bytes(content.encode("utf-8"), media_type=media_type)

    def put_bytes(self, content: bytes, *, media_type: str) -> ImmutableHarnessArtifact:
        if self.read_only:
            raise ValueError('artifact store is read-only')
        if not isinstance(content, bytes):
            raise TypeError("artifact content must be bytes")
        if not content or len(content) > _artifact_limit(media_type):
            raise ValueError("artifact content is empty or exceeds its byte limit")
        if not isinstance(media_type, str) or not media_type or len(media_type) > 255:
            raise ValueError("media_type must be bounded nonempty text")
        digest = hashlib.sha256(content).hexdigest()
        if len(content) <= INLINE_MAX_BYTES and self._inline.put(digest, content, ledger=self.capacity):
            # Source279: one row and its totals in one commit; no ledger reservation, directory or file. An
            # existing file for the digest is not looked up: same digest, same bytes, a small conservative overcount.
            return ImmutableHarnessArtifact(artifact_id=f"sha256:{digest}", sha256=digest, size_bytes=len(content),
                                            media_type=media_type, relative_path=f"blobs/sha256/{digest[:2]}/{digest}")
        if len(content) > MAX_HARNESS_ARTIFACT_BYTES:
            self.capacity.reserve(digest, len(content), large_chat=True)
        else:
            self.capacity.reserve(digest, len(content))
        directory = self.blob_root / digest[:2]
        directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        if not stat.S_ISDIR(directory.lstat().st_mode):
            raise ValueError('artifact prefix must be a real directory')
        if os.name != "nt":
            os.chmod(directory, 0o700)
        target = directory / digest
        if target.exists() or target.is_symlink():
            if not stat.S_ISREG(target.lstat().st_mode):
                raise ValueError("artifact target must be a regular file")
            observed = _read_artifact_file(target, len(content), media_type)
            if hashlib.sha256(observed).hexdigest() != digest or observed != content:
                raise ValueError("existing artifact content failed integrity verification")
        else:
            temporary = None
            try:
                with NamedTemporaryFile(
                    mode="wb", dir=directory, prefix=f".{digest}.", delete=False
                ) as stream:
                    temporary = Path(stream.name)
                    stream.write(content)
                    stream.flush()
                    os.fsync(stream.fileno())
                if target.exists():
                    observed = _read_artifact_file(target, len(content), media_type)
                    if observed != content:
                        raise ValueError("artifact publication race changed content")
                else:
                    os.replace(temporary, target)
                    if os.name != "nt":
                        os.chmod(target, 0o600)
                    _fsync_directory(directory)
            finally:
                if temporary is not None and temporary.exists():
                    temporary.unlink()
        if os.name != "nt":
            os.chmod(target, 0o600)
        relative = target.relative_to(self.root).as_posix()
        return ImmutableHarnessArtifact(
            artifact_id=f"sha256:{digest}",
            sha256=digest,
            size_bytes=len(content),
            media_type=media_type,
            relative_path=relative,
        )

    def read(self, artifact: ImmutableHarnessArtifact) -> bytes:
        if not isinstance(artifact, ImmutableHarnessArtifact):
            raise TypeError("artifact must be an ImmutableHarnessArtifact")
        # Source278: small content may live in the side database. Identity is checked before looking anywhere, and
        # only absence moves to the other place, never a failed check.
        canonical = _canonical(artifact)
        if canonical and artifact.size_bytes <= INLINE_MAX_BYTES:
            content = self._read_inline(artifact)
            return content if content is not None else self._read_file(artifact)
        try:
            return self._read_file(artifact)
        except FileNotFoundError:
            content = self._read_inline(artifact) if canonical else None
            if content is None:
                raise
            return content

    def reference_for(self, digest: str, *, media_type: str) -> ImmutableHarnessArtifact | None:
        """The reference for content this store already holds, as a file or a side row; None when it holds neither."""
        if not isinstance(digest, str) or _DIGEST.fullmatch(digest) is None:
            raise ValueError("artifact digest must be lowercase SHA-256")
        relative = f"blobs/sha256/{digest[:2]}/{digest}"
        # Source279: the same order as read(), so the two never disagree: a row up to INLINE_MAX_BYTES answers first.
        row = self._inline.size(digest)
        if row is not None and row <= INLINE_MAX_BYTES:
            size = row
        else:
            try:
                size = (self.root / relative).lstat().st_size
            except FileNotFoundError:
                if row is None:
                    return None
                size = row
        return ImmutableHarnessArtifact(artifact_id=f"sha256:{digest}", sha256=digest, size_bytes=size,
                                        media_type=media_type, relative_path=relative)

    def _read_inline(self, artifact: ImmutableHarnessArtifact) -> bytes | None:
        return self._inline.read(artifact.sha256, artifact.size_bytes)

    def _read_file(self, artifact: ImmutableHarnessArtifact) -> bytes:
        target = self.root / artifact.relative_path
        resolved_root = self.root.resolve(strict=True)
        resolved = target.resolve(strict=True)
        if resolved_root not in resolved.parents:
            raise ValueError("artifact path escapes the managed root")
        if not stat.S_ISREG(target.lstat().st_mode):
            raise ValueError("artifact path must be a regular file")
        content = _read_artifact_file(target, artifact.size_bytes, artifact.media_type)
        if len(content) != artifact.size_bytes:
            raise ValueError("artifact size failed integrity verification")
        if hashlib.sha256(content).hexdigest() != artifact.sha256:
            raise ValueError("artifact hash failed integrity verification")
        return content


def _relative_path(value: str) -> Path:
    if not isinstance(value, str) or not value:
        raise ValueError("inspection paths must be nonempty strings")
    normalized = value.replace("\\", "/").strip("/")
    parts = tuple(part for part in normalized.split("/") if part and part != ".")
    if not parts or ".." in parts:
        raise ValueError("inspection path traversal is not allowed")
    return Path(*parts)


def _bounded_file(path: Path) -> tuple[str | None, str | None]:
    size = path.stat().st_size
    if size < 0 or size > MAX_REPOSITORY_HASH_BYTES:
        return None, "file_too_large"
    content = path.read_bytes()
    digest = hashlib.sha256(content).hexdigest()
    excerpt = content[:MAX_REPOSITORY_FILE_EXCERPT_BYTES]
    if b"\0" in excerpt:
        return digest, "binary"
    try:
        text = excerpt.decode("utf-8")
    except UnicodeDecodeError:
        return digest, "non_utf8"
    if len(content) > len(excerpt):
        text += f"\n...[TRUNCATED {len(content) - len(excerpt)} BYTES]"
    return digest, text


def inspect_repository(
    repository_root: str | Path,
    inspection_paths: Sequence[str],
) -> str:
    """Return one deterministic bounded read-only repository inspection."""

    root = Path(repository_root).resolve(strict=True)
    if not stat.S_ISDIR(root.lstat().st_mode):
        raise ValueError("repository_root must be a real directory")
    if isinstance(inspection_paths, (str, bytes, bytearray)) or not inspection_paths:
        raise ValueError("inspection_paths must be a nonempty sequence")
    requested = tuple(_relative_path(item) for item in inspection_paths)
    records: list[dict[str, Any]] = []
    truncated = False

    for relative in requested:
        target = root / relative
        if target.is_symlink():
            raise ValueError("inspection path cannot be a symlink")
        resolved = target.resolve(strict=True)
        if root != resolved and root not in resolved.parents:
            raise ValueError("inspection path escapes repository_root")
        candidates: list[Path]
        if target.is_file():
            candidates = [target]
        elif target.is_dir():
            candidates = []
            for directory, names, files in os.walk(target, followlinks=False):
                names[:] = sorted(
                    name
                    for name in names
                    if name not in _EXCLUDED_NAMES
                    and not (Path(directory) / name).is_symlink()
                )
                for name in sorted(files):
                    candidate = Path(directory) / name
                    if candidate.is_symlink():
                        continue
                    candidates.append(candidate)
                    if len(candidates) + len(records) >= MAX_REPOSITORY_INSPECTION_FILES:
                        truncated = True
                        break
                if truncated:
                    break
        else:
            raise ValueError("inspection path must be a regular file or directory")

        for candidate in candidates:
            if len(records) >= MAX_REPOSITORY_INSPECTION_FILES:
                truncated = True
                break
            digest, excerpt = _bounded_file(candidate)
            records.append(
                {
                    "path": candidate.relative_to(root).as_posix(),
                    "size_bytes": candidate.stat().st_size,
                    "sha256": digest,
                    "excerpt": excerpt,
                }
            )
        if truncated:
            break

    payload = {
        "schema": "agent-rocko.repository-inspection.v1",
        "requested_paths": [path.as_posix() for path in requested],
        "files": records,
        "truncated": truncated,
    }
    encoded = json.dumps(
        payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")
    while len(encoded) > MAX_REPOSITORY_INSPECTION_BYTES and records:
        records.pop()
        payload["truncated"] = True
        encoded = json.dumps(
            payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")
        ).encode("utf-8")
    if len(encoded) > MAX_REPOSITORY_INSPECTION_BYTES:
        raise ValueError("repository inspection metadata exceeds its byte limit")
    return encoded.decode("utf-8")


__all__ = [
    "MAX_HARNESS_ARTIFACT_BYTES",
    "MAX_REPOSITORY_FILE_EXCERPT_BYTES",
    "MAX_REPOSITORY_HASH_BYTES",
    "MAX_REPOSITORY_INSPECTION_BYTES",
    "MAX_REPOSITORY_INSPECTION_FILES",
    "ImmutableHarnessArtifact",
    "ImmutableHarnessArtifactStore",
    "inspect_repository",
]
