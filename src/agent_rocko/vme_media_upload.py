"""Bounded, resumable browser media staging before immutable artifact publication."""

from __future__ import annotations

import base64
import binascii
from contextlib import contextmanager
import hashlib
import os
from pathlib import Path
import re
import shutil
import sqlite3
import stat
import threading
import time
from typing import Callable, Iterator

from .media_type_compatibility import same_verified_media_type
from .product_artifacts import ProductArtifactConflict, ProductArtifactStore


MAX_UPLOAD_BYTES = 8 * 1024 * 1024 * 1024
MAX_CHUNK_BYTES = 4 * 1024 * 1024
MAX_ACTIVE_UPLOADS = 2
MAX_STAGED_BYTES = 2 * MAX_UPLOAD_BYTES
UPLOAD_TTL_NS = 24 * 3600 * 1_000_000_000
MIN_FREE_BYTES = 128 * 1024 * 1024
_UPLOAD_ID = re.compile(r"vme-upload-[0-9a-f]{32}\Z")
_SHA256 = re.compile(r"[0-9a-f]{64}\Z")
_NOFOLLOW = getattr(os, "O_NOFOLLOW", 0)


class VmeMediaUploadError(RuntimeError):
    def __init__(self, code: str, message: str, *, status: int = 400) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status


class VmeMediaUploadStore:
    """Owns only private staging files; project registration remains a timeline command."""

    def __init__(
        self,
        root: str | Path,
        artifacts: ProductArtifactStore,
        *,
        allowed_media_types: frozenset[str],
        signature_matches: Callable[[str, bytes], bool],
    ) -> None:
        if not isinstance(artifacts, ProductArtifactStore):
            raise TypeError("artifacts must be a ProductArtifactStore")
        self.root = Path(os.path.abspath(os.fspath(root)))
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        mode = self.root.lstat().st_mode
        if stat.S_ISLNK(mode) or not stat.S_ISDIR(mode):
            raise ValueError("media upload staging root must be a real directory")
        self.database = self.root / "uploads.sqlite"
        if self.database.exists() and not stat.S_ISREG(self.database.lstat().st_mode):
            raise ValueError("media upload database must be a regular file")
        self.artifacts = artifacts
        self.allowed_media_types = allowed_media_types
        self.signature_matches = signature_matches
        self._lock = threading.RLock()
        with self._connection() as connection:
            version = int(connection.execute("PRAGMA user_version").fetchone()[0])
            if version not in (0, 1):
                raise ValueError("media upload database version is unsupported")
            connection.execute("""CREATE TABLE IF NOT EXISTS uploads (
                upload_id TEXT PRIMARY KEY,
                owner_id TEXT NOT NULL,
                media_type TEXT NOT NULL,
                size_bytes INTEGER NOT NULL,
                received_bytes INTEGER NOT NULL,
                state TEXT NOT NULL,
                artifact_id TEXT,
                updated_at_ns INTEGER NOT NULL
            )""")
            connection.execute("PRAGMA user_version=1")

    @contextmanager
    def _connection(self) -> Iterator[sqlite3.Connection]:
        connection = sqlite3.connect(self.database, timeout=5, isolation_level=None)
        try:
            connection.row_factory = sqlite3.Row
            connection.execute("PRAGMA busy_timeout=5000")
            connection.execute("PRAGMA trusted_schema=OFF")
            connection.execute("PRAGMA synchronous=FULL")
            yield connection
        finally:
            connection.close()

    @staticmethod
    def _identity(upload_id: str) -> str:
        if not isinstance(upload_id, str) or _UPLOAD_ID.fullmatch(upload_id) is None:
            raise VmeMediaUploadError("vme.upload_invalid", "Upload identity is invalid")
        return upload_id

    def _part(self, upload_id: str) -> Path:
        return self.root / (self._identity(upload_id) + ".part")

    @staticmethod
    def _state(row: sqlite3.Row) -> dict[str, object]:
        return {
            "upload_id": row["upload_id"],
            "state": row["state"],
            "media_type": row["media_type"],
            "size_bytes": row["size_bytes"],
            "bytes_received": row["received_bytes"],
            "artifact_id": row["artifact_id"],
        }

    @staticmethod
    def _owned(connection: sqlite3.Connection, upload_id: str, owner_id: str) -> sqlite3.Row:
        row = connection.execute("SELECT * FROM uploads WHERE upload_id=?", (upload_id,)).fetchone()
        if row is None or row["owner_id"] != owner_id or row["state"] == "expired":
            raise VmeMediaUploadError("vme.upload_not_found", "Upload was not found", status=404)
        return row

    def _prune(self, connection: sqlite3.Connection) -> None:
        expired = connection.execute(
            "SELECT upload_id FROM uploads WHERE state='expired'"
        ).fetchall()
        for row in expired:
            self._part(str(row["upload_id"])).unlink(missing_ok=True)
        connection.execute("DELETE FROM uploads WHERE state='expired'")

    def begin(self, owner_id: str, upload_id: str, media_type: str, size_bytes: int) -> dict[str, object]:
        self._identity(upload_id)
        if media_type not in self.allowed_media_types:
            raise VmeMediaUploadError("vme.media_type_unsupported", "Media type is not supported", status=415)
        if type(size_bytes) is not int or not 1 <= size_bytes <= MAX_UPLOAD_BYTES:
            raise VmeMediaUploadError("vme.upload_size_invalid", "Media exceeds the 8 GiB upload limit", status=413)
        with self._lock, self._connection() as connection:
            now = time.time_ns()
            # Commit expiration before deleting files so failed admission cannot
            # restore active progress for a file that has already been removed.
            connection.execute(
                "UPDATE uploads SET state='expired' WHERE updated_at_ns<? AND state!='expired'",
                (now - UPLOAD_TTL_NS,),
            )
            connection.execute("BEGIN IMMEDIATE")
            self._prune(connection)
            existing = connection.execute("SELECT * FROM uploads WHERE upload_id=?", (upload_id,)).fetchone()
            if existing is not None:
                if (existing["owner_id"], existing["media_type"], existing["size_bytes"]) != (
                    owner_id, media_type, size_bytes
                ):
                    raise VmeMediaUploadError("vme.upload_conflict", "Upload identity belongs to another request", status=409)
                connection.execute("COMMIT")
                return self._state(existing)
            active, reserved = connection.execute(
                "SELECT COUNT(*),COALESCE(SUM(size_bytes),0) FROM uploads WHERE state='active'"
            ).fetchone()
            if active >= MAX_ACTIVE_UPLOADS or reserved + size_bytes > MAX_STAGED_BYTES:
                raise VmeMediaUploadError("vme.upload_capacity", "Too many media uploads are in progress", status=429)
            if shutil.disk_usage(self.root).free < 2 * (reserved + size_bytes) + MIN_FREE_BYTES:
                raise VmeMediaUploadError("vme.upload_disk_full", "Not enough free space to stage this media", status=507)
            part = self._part(upload_id)
            try:
                if stat.S_ISREG(part.lstat().st_mode):
                    part.unlink(missing_ok=True)
            except FileNotFoundError:
                pass
            descriptor = os.open(part, os.O_CREAT | os.O_EXCL | os.O_WRONLY | _NOFOLLOW, 0o600)
            os.close(descriptor)
            try:
                connection.execute(
                    "INSERT INTO uploads VALUES (?,?,?,?,?,?,?,?)",
                    (upload_id, owner_id, media_type, size_bytes, 0, "active", None, now),
                )
                connection.execute("COMMIT")
            except BaseException:
                part.unlink(missing_ok=True)
                raise
            return self.status(owner_id, upload_id)

    def status(self, owner_id: str, upload_id: str) -> dict[str, object]:
        self._identity(upload_id)
        with self._lock, self._connection() as connection:
            return self._state(self._owned(connection, upload_id, owner_id))

    @staticmethod
    def _chunk(encoded: str, declared_sha256: str) -> bytes:
        if not isinstance(encoded, str) or len(encoded) > 4 * ((MAX_CHUNK_BYTES + 2) // 3):
            raise VmeMediaUploadError("vme.upload_chunk_invalid", "Media chunk exceeds its bound")
        if not isinstance(declared_sha256, str) or _SHA256.fullmatch(declared_sha256) is None:
            raise VmeMediaUploadError("vme.upload_chunk_invalid", "Media chunk digest is invalid")
        try:
            chunk = base64.b64decode(encoded, validate=True)
        except (binascii.Error, ValueError) as exc:
            raise VmeMediaUploadError("vme.upload_chunk_invalid", "Media chunk is not base64") from exc
        if not chunk or len(chunk) > MAX_CHUNK_BYTES or base64.b64encode(chunk).decode("ascii") != encoded:
            raise VmeMediaUploadError("vme.upload_chunk_invalid", "Media chunk encoding is invalid")
        if hashlib.sha256(chunk).hexdigest() != declared_sha256:
            raise VmeMediaUploadError("vme.upload_chunk_mismatch", "Media chunk digest differs", status=409)
        return chunk

    def append(
        self, owner_id: str, upload_id: str, offset: int, encoded: str, sha256: str,
        *, check_active: Callable[[], None],
    ) -> dict[str, object]:
        self._identity(upload_id)
        chunk = self._chunk(encoded, sha256)
        if type(offset) is not int or offset < 0:
            raise VmeMediaUploadError("vme.upload_offset_invalid", "Media chunk offset is invalid")
        with self._lock, self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = self._owned(connection, upload_id, owner_id)
            if row["state"] != "active":
                raise VmeMediaUploadError("vme.upload_conflict", "Upload is no longer active", status=409)
            received = int(row["received_bytes"])
            if offset + len(chunk) > row["size_bytes"]:
                raise VmeMediaUploadError("vme.upload_size_invalid", "Media chunk exceeds declared size", status=413)
            part = self._part(upload_id)
            try:
                part_mode = part.lstat().st_mode
            except FileNotFoundError as exc:
                raise VmeMediaUploadError(
                    "vme.upload_conflict", "Staged media is missing; discard this upload", status=409
                ) from exc
            if stat.S_ISLNK(part_mode):
                raise VmeMediaUploadError("vme.upload_conflict", "Staged media is not a regular file", status=409)
            descriptor = os.open(part, os.O_RDWR | _NOFOLLOW)
            try:
                if not stat.S_ISREG(os.fstat(descriptor).st_mode):
                    raise VmeMediaUploadError("vme.upload_conflict", "Staged media is not a regular file", status=409)
                with os.fdopen(descriptor, "r+b") as stream:
                    descriptor = -1
                    actual = os.fstat(stream.fileno()).st_size
                    if actual < received:
                        raise VmeMediaUploadError("vme.upload_conflict", "Staged media is incomplete", status=409)
                    if actual > received:
                        stream.truncate(received)  # An uncommitted write is safe to replay.
                    if offset < received and offset + len(chunk) <= received:
                        stream.seek(offset)
                        if stream.read(len(chunk)) != chunk:
                            raise VmeMediaUploadError("vme.upload_conflict", "Retried chunk differs", status=409)
                    elif offset == received:
                        check_active()
                        stream.seek(received)
                        stream.write(chunk)
                        stream.flush()
                        os.fsync(stream.fileno())
                        check_active()
                        received += len(chunk)
                        connection.execute(
                            "UPDATE uploads SET received_bytes=?,updated_at_ns=? WHERE upload_id=?",
                            (received, time.time_ns(), upload_id),
                        )
                    else:
                        raise VmeMediaUploadError("vme.upload_offset_invalid", "Chunk offset differs from saved progress", status=409)
            finally:
                if descriptor >= 0:
                    os.close(descriptor)
            connection.execute("COMMIT")
            return self.status(owner_id, upload_id)

    def finish(
        self, owner_id: str, upload_id: str, *, check_active: Callable[[], None],
        publish_file: Callable[[Path], str] | None = None,
    ) -> dict[str, object]:
        self._identity(upload_id)
        with self._lock, self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = self._owned(connection, upload_id, owner_id)
            if row["state"] == "complete":
                connection.execute("COMMIT")
                return self._state(row)
            if row["state"] != "active" or row["received_bytes"] != row["size_bytes"]:
                raise VmeMediaUploadError("vme.upload_incomplete", "Upload is not complete", status=409)
            part = self._part(upload_id)
            if not part.is_file() or stat.S_ISLNK(part.lstat().st_mode) or part.stat().st_size != row["size_bytes"]:
                raise VmeMediaUploadError("vme.upload_conflict", "Staged media differs from saved progress", status=409)
            with part.open("rb") as stream:
                if not self.signature_matches(str(row["media_type"]), stream.read(64)):
                    raise VmeMediaUploadError("vme.media_type_mismatch", "Media bytes do not match the declared type", status=415)
            check_active()
            if publish_file is not None:
                # Package files commit straight to their verified acquisition
                # cache. Publishing a second unreferenced Media blob would leak
                # large files when the user chooses not to install the package.
                artifact_id = publish_file(part)
                if not isinstance(artifact_id, str) or not re.fullmatch(r"sha256:[0-9a-f]{64}", artifact_id):
                    raise ValueError("upload publisher returned an invalid content identity")
                check_active()
                connection.execute(
                    "UPDATE uploads SET state='complete',artifact_id=?,updated_at_ns=? WHERE upload_id=?",
                    (artifact_id, time.time_ns(), upload_id),
                )
                connection.execute("COMMIT")
                part.unlink(missing_ok=True)
                return self.status(owner_id, upload_id)
            try:
                manifest = self.artifacts.put_file(
                    part, media_type=str(row["media_type"]), producer="agent-rocko.vme.upload",
                    expected_size_bytes=int(row["size_bytes"]), cancel_check=lambda: self._cancelled(check_active),
                )
            except ProductArtifactConflict:
                digest = hashlib.sha256()
                with part.open("rb") as stream:
                    while chunk := stream.read(MAX_CHUNK_BYTES):
                        check_active()
                        digest.update(chunk)
                manifest = self.artifacts.verify(
                    "sha256:" + digest.hexdigest(), cancel_check=lambda: self._cancelled(check_active)
                )
                if manifest.size_bytes != row["size_bytes"] or not same_verified_media_type(manifest.media_type, row["media_type"]):
                    raise VmeMediaUploadError("vme.upload_conflict", "Existing media metadata differs", status=409)
            # storage-engine rework 2: the same bytes may already exist as generated media; record that a person
            # uploaded them, so the storage cleanup never takes them as finished generation.
            self.artifacts.mark_imported(manifest.artifact_id, producer="agent-rocko.vme.upload")
            check_active()
            connection.execute(
                "UPDATE uploads SET state='complete',artifact_id=?,updated_at_ns=? WHERE upload_id=?",
                (manifest.artifact_id, time.time_ns(), upload_id),
            )
            connection.execute("COMMIT")
            part.unlink(missing_ok=True)
            return self.status(owner_id, upload_id)

    @staticmethod
    def _cancelled(check_active: Callable[[], None]) -> bool:
        try:
            check_active()
            return False
        except Exception:
            return True

    def abort(self, owner_id: str, upload_id: str) -> dict[str, object]:
        self._identity(upload_id)
        with self._lock, self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = self._owned(connection, upload_id, owner_id)
            if row["state"] == "active":
                connection.execute(
                    "UPDATE uploads SET state='aborted',updated_at_ns=? WHERE upload_id=?",
                    (time.time_ns(), upload_id),
                )
            connection.execute("COMMIT")
            self._part(upload_id).unlink(missing_ok=True)
            return self.status(owner_id, upload_id)


__all__ = [
    "MAX_UPLOAD_BYTES", "MAX_CHUNK_BYTES", "VmeMediaUploadError", "VmeMediaUploadStore",
]
