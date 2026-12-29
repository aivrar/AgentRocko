"""Immutable content-addressed product media, lineage, and retention authority."""

from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
import stat
import threading
import time
from collections import OrderedDict
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from typing import Any, Callable
from .media_library_filters import NAME_SQL, SORTS, media_sort_key, media_sql_filters

from .artifact_curation import (
    ArtifactCurationBatch,
    ArtifactCurationDesired,
    ArtifactCurationState,
    artifact_curation_change_token,
    normalize_artifact_curation_label,
    validate_artifact_curation_idempotency_key,
)


PRODUCT_ARTIFACT_SCHEMA_VERSION = 1
PRODUCT_ARTIFACT_STORE_SCHEMA_VERSION = 4
DEFAULT_MAX_PRODUCT_ARTIFACT_BYTES = 512 * 1024 * 1024 * 1024
MAX_ARTIFACT_MANIFEST_BYTES = 64 * 1024
MAX_ARTIFACT_PARENTS = 256
MAX_ARTIFACT_REFERENCES = 100_000
MAX_ARTIFACT_DIRECTORY_PAGE = 100
MAX_ARTIFACT_CURATION_PAGE = 100
ARTIFACTS_READ_ACTIONS = (
    "capabilities",
    "curation_page",
    "curation_collections",
    "media_page",
    "image_validate",
    "storage_budget",
)
MAX_ARTIFACT_CURATION_REPLAY_RECEIPTS = 256
MAX_ARTIFACT_CURATION_RESPONSE_BYTES = 4 * 1024 * 1024
ARTIFACT_TRANSFER_CHUNK_BYTES = 1024 * 1024
MAX_VERIFIED_ARTIFACT_CACHE_ENTRIES = 256
# S2-P2-01: verifications of an existing blob, each outside the write lock, before a concurrent replacement fails.
_BLOB_VERIFY_ATTEMPTS = 3
_EXPIRED_CURATION_RECEIPT = b'{"expired":true,"schema_version":1}'

_SHA256 = re.compile(r"^[0-9a-f]{64}$")
_ARTIFACT_ID = re.compile(r"^sha256:[0-9a-f]{64}$")
_OPAQUE_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/-]{0,255}$")
_OWNER_KINDS = frozenset(
    {
        "operation",
        "job",
        "project",
        "canvas",
        "component",
        "curation",
        "system",
    }
)
_MAX_SQLITE_INTEGER = (1 << 63) - 1
# Storage cleanup (owner decision 1, bug F7): what release_finished_generation reads and reports.
_GENERATION_OWNER_KINDS = frozenset({"operation", "job"})
GENERATION_OWNER_STATES = ("ended", "active", "unknown")
GENERATION_KEEP_REASONS = (
    "not_library_media", "imported", "no_generation_record", "pinned", "curated", "project", "canvas",
    "component", "system", "lineage_parent", "retained", "owner_active", "owner_unknown",
    "references_over_bound", "unknown_reference",
)
# The producers that store a person's own file, not generated work (searched 2026-11-23: every put_bytes, put_file
# and ensure_file producer in src/agent_rocko). release_finished_generation never takes their items;
# release_imported takes only theirs. A new upload or import path adds its producer here.
IMPORTED_PRODUCERS = frozenset({
    "agent-rocko.vme.upload",              # vme_media_upload.py: a person's chunked upload
    "agent-rocko.vme.ingress",             # vme_application_services.py: inline media sent with a VME request
    "agent-rocko.vme.project-import",      # vme_project_import.py: the original of an imported donor project
    "agent-rocko.comfy.bridge",            # comfy_bridge.py: media handed to a ComfyUI bridge node as input
    "agent-rocko.workspace-attachment",    # workspace_experiments.py: a workspace file the person attached
    "workspaces.project_file",             # workspace_materialization.py: a copy of a file of the person's project
})
IMPORTED_KEEP_REASONS = ("not_library_media", "not_imported", "referenced", "curated", "lineage_parent")
# Rework 2: a person's upload or import whose bytes already exist reuses the existing manifest, producer included. The
# import path then records the person's copy with mark_imported: one system reference (owner IMPORT_MARK_OWNER,
# reference_id IMPORT_MARK_OWNER + ":" + the digest), which both release steps read as "imported". It is not a hold of
# its own: release_imported removes it with the item.
IMPORT_MARK_OWNER = "person-import"
_IMPORT_MARK_SQL = ("EXISTS(SELECT 1 FROM product_artifact_references AS m WHERE m.artifact_id={} "
                    "AND m.owner_kind='system' AND m.owner_id='" + IMPORT_MARK_OWNER + "')")
MAX_GENERATION_SCAN_REFERENCES = 32
MAX_RELEASE_REFERENCES = 1000


def _library_media(manifest: Any) -> bool:
    """generation_scan's set: image, audio and video, and export bundles."""
    return manifest.media_type.lower().startswith(("image/", "audio/", "video/")) or (
        manifest.producer == "artifacts.export_bundle")


class ProductArtifactError(RuntimeError):
    """Base error for immutable product artifact operations."""


class ProductArtifactConflict(ProductArtifactError):
    """Raised when immutable metadata or reference identity conflicts."""


class ProductArtifactIntegrityError(ProductArtifactError):
    """Raised when a blob or durable manifest fails verification."""


class ProductArtifactCancellationError(ProductArtifactError):
    """Raised when cooperative artifact I/O cancellation is requested."""


class _BlobIdentityChanged(Exception):
    """Internal: a blob verified outside the write lock changed before the lock was taken."""


def _canonical_json(value: Any) -> bytes:
    try:
        encoded = json.dumps(
            value,
            ensure_ascii=False,
            allow_nan=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
    except (RecursionError, TypeError, ValueError) as exc:
        raise ValueError("value must be finite JSON") from exc
    if len(encoded) > MAX_ARTIFACT_MANIFEST_BYTES:
        raise ValueError("artifact manifest exceeds its byte limit")
    return encoded


def _curation_json(value: Any, *, maximum: int = 2 * 1024 * 1024) -> bytes:
    try:
        encoded = json.dumps(
            value,
            ensure_ascii=False,
            allow_nan=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
    except (RecursionError, TypeError, ValueError) as exc:
        raise ValueError("artifact curation value must be finite JSON") from exc
    if len(encoded) > maximum:
        raise ValueError("artifact curation value exceeds its byte bound")
    return encoded


def _json_mapping(value: Mapping[str, Any], field: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping) or any(not isinstance(key, str) for key in value):
        raise TypeError(f"{field} must be a JSON object with string keys")
    return MappingProxyType(json.loads(_canonical_json(dict(value))))


def _opaque_id(value: Any, field: str) -> str:
    if not isinstance(value, str) or _OPAQUE_ID.fullmatch(value) is None:
        raise ValueError(f"{field} must be a bounded opaque identifier")
    return value


def _artifact_id(value: Any) -> str:
    if not isinstance(value, str) or _ARTIFACT_ID.fullmatch(value) is None:
        raise ValueError("artifact_id must be a sha256 content identity")
    return value


def _media_type(value: Any) -> str:
    if (
        not isinstance(value, str)
        or not value
        or len(value.encode("ascii", "ignore")) != len(value)
        or len(value) > 255
        or "/" not in value
        or any(character in value for character in "\r\n\0")
    ):
        raise ValueError("media_type must be bounded ASCII MIME text")
    return value


def _positive(value: Any, field: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValueError(f"{field} must be a positive integer")
    return value


@dataclass(frozen=True)
class ProductArtifactManifest:
    """Immutable manifest for one content-addressed blob."""

    schema_version: int
    artifact_id: str
    sha256: str
    size_bytes: int
    media_type: str
    created_at_ns: int
    relative_path: str
    producer: str
    operation_id: str | None
    job_id: str | None
    parent_artifact_ids: tuple[str, ...]
    provenance: Mapping[str, Any]
    metadata: Mapping[str, Any]

    def __post_init__(self) -> None:
        if self.schema_version != PRODUCT_ARTIFACT_SCHEMA_VERSION:
            raise ValueError("artifact schema_version is unsupported")
        _artifact_id(self.artifact_id)
        if not isinstance(self.sha256, str) or _SHA256.fullmatch(self.sha256) is None:
            raise ValueError("sha256 must be lowercase SHA-256")
        if self.artifact_id != f"sha256:{self.sha256}":
            raise ValueError("artifact_id and sha256 disagree")
        _positive(self.size_bytes, "size_bytes")
        _media_type(self.media_type)
        _positive(self.created_at_ns, "created_at_ns")
        expected_path = f"blobs/sha256/{self.sha256[:2]}/{self.sha256}"
        if self.relative_path != expected_path:
            raise ValueError("relative_path is not canonical")
        _opaque_id(self.producer, "producer")
        if self.operation_id is not None:
            _opaque_id(self.operation_id, "operation_id")
        if self.job_id is not None:
            _opaque_id(self.job_id, "job_id")
        parents = tuple(self.parent_artifact_ids)
        if len(parents) > MAX_ARTIFACT_PARENTS or len(set(parents)) != len(parents):
            raise ValueError("parent artifacts are duplicate or exceed their bound")
        for parent in parents:
            _artifact_id(parent)
            if parent == self.artifact_id:
                raise ValueError("artifact cannot be its own parent")
        object.__setattr__(self, "parent_artifact_ids", parents)
        object.__setattr__(
            self, "provenance", _json_mapping(self.provenance, "provenance")
        )
        object.__setattr__(self, "metadata", _json_mapping(self.metadata, "metadata"))
        _canonical_json(self.as_dict())

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "artifact_id": self.artifact_id,
            "sha256": self.sha256,
            "size_bytes": self.size_bytes,
            "media_type": self.media_type,
            "created_at_ns": self.created_at_ns,
            "relative_path": self.relative_path,
            "producer": self.producer,
            "operation_id": self.operation_id,
            "job_id": self.job_id,
            "parent_artifact_ids": list(self.parent_artifact_ids),
            "provenance": json.loads(_canonical_json(dict(self.provenance))),
            "metadata": json.loads(_canonical_json(dict(self.metadata))),
        }

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> "ProductArtifactManifest":
        if not isinstance(value, Mapping):
            raise TypeError("artifact manifest must be an object")
        expected = tuple(cls.__dataclass_fields__)
        if set(value) != set(expected):
            raise ValueError("artifact manifest fields differ from the contract")
        fields = dict(value)
        fields["parent_artifact_ids"] = tuple(fields["parent_artifact_ids"])
        return cls(**fields)


@dataclass(frozen=True)
class ProductArtifactReference:
    reference_id: str
    artifact_id: str
    owner_kind: str
    owner_id: str
    purpose: str
    created_at_ns: int
    retain_until_ns: int | None

    def __post_init__(self) -> None:
        _opaque_id(self.reference_id, "reference_id")
        _artifact_id(self.artifact_id)
        if self.owner_kind not in _OWNER_KINDS:
            raise ValueError("owner_kind is unsupported")
        _opaque_id(self.owner_id, "owner_id")
        _opaque_id(self.purpose, "purpose")
        _positive(self.created_at_ns, "created_at_ns")
        if self.retain_until_ns is not None:
            _positive(self.retain_until_ns, "retain_until_ns")
            if self.retain_until_ns < self.created_at_ns:
                raise ValueError("retain_until_ns cannot precede creation")

    def as_dict(self) -> dict[str, Any]:
        return {
            "reference_id": self.reference_id,
            "artifact_id": self.artifact_id,
            "owner_kind": self.owner_kind,
            "owner_id": self.owner_id,
            "purpose": self.purpose,
            "created_at_ns": self.created_at_ns,
            "retain_until_ns": self.retain_until_ns,
        }


@dataclass(frozen=True)
class ProductArtifactDirectoryPage:
    """One atomic keyset page and its collection-level change token."""

    revision: int
    manifests: tuple[ProductArtifactManifest, ...]
    order: str = "artifact_id"

    def __post_init__(self) -> None:
        _positive(self.revision, "revision")
        manifests = tuple(self.manifests)
        if len(manifests) > MAX_ARTIFACT_DIRECTORY_PAGE:
            raise ValueError("artifact directory page exceeds its bound")
        if any(not isinstance(item, ProductArtifactManifest) for item in manifests):
            raise TypeError("manifests must contain ProductArtifactManifest values")
        artifact_ids = tuple(item.artifact_id for item in manifests)
        if self.order == "artifact_id":
            ordered = artifact_ids == tuple(sorted(set(artifact_ids)))
        elif self.order in SORTS:
            keys = tuple(media_sort_key(item, self.order) for item in manifests)
            ordered = (
                len(set(artifact_ids)) == len(artifact_ids)
                and keys == tuple(sorted(keys, reverse=self.order in ("newest", "size")))
            )
        else:
            raise ValueError("artifact directory page order is invalid")
        if not ordered:
            raise ValueError("artifact directory page must be unique and sorted")
        object.__setattr__(self, "manifests", manifests)


@dataclass(frozen=True)
class ProductArtifactCurationEntry:
    manifest: ProductArtifactManifest
    curation: ArtifactCurationState

    def __post_init__(self) -> None:
        if not isinstance(self.manifest, ProductArtifactManifest):
            raise TypeError("manifest must be ProductArtifactManifest")
        if not isinstance(self.curation, ArtifactCurationState):
            raise TypeError("curation must be ArtifactCurationState")
        if self.manifest.artifact_id != self.curation.artifact_id:
            raise ValueError("curation entry identities disagree")
        if not self.curation.present:
            raise ValueError("curation pages contain only present records")

    def as_dict(self) -> dict[str, Any]:
        return {
            "manifest": self.manifest.as_dict(),
            "curation": self.curation.as_dict(),
        }


@dataclass(frozen=True)
class ProductArtifactCurationPage:
    artifact_inventory_revision: int
    curation_revision: int
    entries: tuple[ProductArtifactCurationEntry, ...]
    next_after_artifact_id: str | None
    has_more: bool

    def __post_init__(self) -> None:
        _positive(self.artifact_inventory_revision, "artifact_inventory_revision")
        if (
            isinstance(self.curation_revision, bool)
            or not isinstance(self.curation_revision, int)
            or self.curation_revision < 0
        ):
            raise ValueError("curation_revision must be nonnegative")
        entries = tuple(self.entries)
        if len(entries) > MAX_ARTIFACT_CURATION_PAGE or any(
            not isinstance(entry, ProductArtifactCurationEntry) for entry in entries
        ):
            raise ValueError("curation page entries are invalid or exceed their bound")
        identities = tuple(entry.manifest.artifact_id for entry in entries)
        if identities != tuple(sorted(set(identities))):
            raise ValueError("curation page entries must be unique and sorted")
        if not isinstance(self.has_more, bool):
            raise TypeError("has_more must be boolean")
        expected_next = identities[-1] if self.has_more and identities else None
        if self.next_after_artifact_id != expected_next:
            raise ValueError("curation page continuation is inconsistent")
        object.__setattr__(self, "entries", entries)

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema_version": 1,
            "artifact_inventory_revision": self.artifact_inventory_revision,
            "curation_revision": self.curation_revision,
            "entries": [entry.as_dict() for entry in self.entries],
            "next_after_artifact_id": self.next_after_artifact_id,
            "has_more": self.has_more,
        }


@dataclass(frozen=True)
class ProductArtifactCurationCollectionCount:
    collection: str
    count: int

    def __post_init__(self) -> None:
        _key, display = normalize_artifact_curation_label(
            self.collection,
            "collection",
        )
        if display != self.collection:
            raise ValueError("collection count label is not normalized")
        _positive(self.count, "count")

    def as_dict(self) -> dict[str, Any]:
        return {"collection": self.collection, "count": self.count}


@dataclass(frozen=True)
class ProductArtifactCurationCollectionPage:
    artifact_inventory_revision: int
    curation_revision: int
    collections: tuple[ProductArtifactCurationCollectionCount, ...]
    next_after_collection: str | None
    has_more: bool

    def __post_init__(self) -> None:
        _positive(self.artifact_inventory_revision, "artifact_inventory_revision")
        if (
            isinstance(self.curation_revision, bool)
            or not isinstance(self.curation_revision, int)
            or self.curation_revision < 0
        ):
            raise ValueError("curation_revision must be nonnegative")
        values = tuple(self.collections)
        if len(values) > MAX_ARTIFACT_CURATION_PAGE or any(
            not isinstance(value, ProductArtifactCurationCollectionCount)
            for value in values
        ):
            raise ValueError("collection page is invalid or exceeds its bound")
        keys = tuple(
            normalize_artifact_curation_label(value.collection, "collection")[0]
            for value in values
        )
        if keys != tuple(sorted(set(keys))):
            raise ValueError("collection page must be unique and sorted")
        if not isinstance(self.has_more, bool):
            raise TypeError("has_more must be boolean")
        expected_next = values[-1].collection if self.has_more and values else None
        if self.next_after_collection != expected_next:
            raise ValueError("collection page continuation is inconsistent")
        object.__setattr__(self, "collections", values)

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema_version": 1,
            "artifact_inventory_revision": self.artifact_inventory_revision,
            "curation_revision": self.curation_revision,
            "collections": [value.as_dict() for value in self.collections],
            "next_after_collection": self.next_after_collection,
            "has_more": self.has_more,
        }


class ProductArtifactStore:
    """Large-blob CAS with immutable manifests and reference-aware deletion."""

    def __init__(
        self,
        root: str | Path,
        *,
        max_artifact_bytes: int = DEFAULT_MAX_PRODUCT_ARTIFACT_BYTES,
        busy_timeout_ms: int = 5_000,
        read_only_blobs: bool = False,
    ) -> None:
        if not isinstance(read_only_blobs, bool):
            raise TypeError("read_only_blobs must be a boolean")
        self.read_only_blobs = read_only_blobs
        self.root = Path(os.path.abspath(os.fspath(root)))
        self.blob_root = self.root / "blobs" / "sha256"
        self.temporary_root = self.root / "temporary"
        self.database_path = self.root / "artifact-manifests.sqlite3"
        self.max_artifact_bytes = _positive(max_artifact_bytes, "max_artifact_bytes")
        if (
            isinstance(busy_timeout_ms, bool)
            or not isinstance(busy_timeout_ms, int)
            or not 1 <= busy_timeout_ms <= 60_000
        ):
            raise ValueError("busy_timeout_ms must be between 1 and 60000")
        self.busy_timeout_ms = busy_timeout_ms
        # Product blobs are immutable and content-addressed.  Keep only a bounded
        # in-memory receipt for a blob whose exact filesystem identity was fully
        # hashed by this store instance.  Repeated media Range requests can then
        # avoid re-reading a multi-gigabyte blob, while any replacement or metadata
        # change forces a fresh full verification.
        self._verified_blob_cache: OrderedDict[
            str, tuple[str, str, tuple[int, int, int, int, int]]
        ] = OrderedDict()
        self._verified_blob_cache_lock = threading.Lock()
        self._prepare_roots()
        self._initialize()

    @staticmethod
    def _blob_stat_identity(metadata: os.stat_result) -> tuple[int, int, int, int, int]:
        return (
            int(metadata.st_dev),
            int(metadata.st_ino),
            int(metadata.st_size),
            int(metadata.st_mtime_ns),
            int(metadata.st_ctime_ns),
        )

    def _cached_blob_is_verified(
        self,
        manifest: ProductArtifactManifest,
        identity: tuple[int, int, int, int, int],
    ) -> bool:
        expected = (manifest.sha256, manifest.relative_path, identity)
        with self._verified_blob_cache_lock:
            cached = self._verified_blob_cache.get(manifest.artifact_id)
            if cached != expected:
                if cached is not None:
                    self._verified_blob_cache.pop(manifest.artifact_id, None)
                return False
            self._verified_blob_cache.move_to_end(manifest.artifact_id)
            return True

    def _remember_verified_blob(
        self,
        manifest: ProductArtifactManifest,
        identity: tuple[int, int, int, int, int],
    ) -> None:
        with self._verified_blob_cache_lock:
            self._verified_blob_cache[manifest.artifact_id] = (
                manifest.sha256,
                manifest.relative_path,
                identity,
            )
            self._verified_blob_cache.move_to_end(manifest.artifact_id)
            while len(self._verified_blob_cache) > MAX_VERIFIED_ARTIFACT_CACHE_ENTRIES:
                self._verified_blob_cache.popitem(last=False)

    def _forget_verified_blob(self, artifact_id: str) -> None:
        with self._verified_blob_cache_lock:
            self._verified_blob_cache.pop(artifact_id, None)

    def _prepare_roots(self) -> None:
        for path in (self.root, self.blob_root, self.temporary_root):
            path.mkdir(parents=True, exist_ok=True, mode=0o700)
            mode = path.lstat().st_mode
            if stat.S_ISLNK(mode) or not stat.S_ISDIR(mode):
                raise ProductArtifactError(
                    "artifact store roots must be real directories"
                )
            if os.name != "nt":
                os.chmod(path, 0o700)
        if self.database_path.exists() or self.database_path.is_symlink():
            mode = self.database_path.lstat().st_mode
            if stat.S_ISLNK(mode) or not stat.S_ISREG(mode):
                raise ProductArtifactError("artifact database must be a regular file")

    @contextmanager
    def _connection(self) -> Iterator[sqlite3.Connection]:
        connection = sqlite3.connect(
            self.database_path,
            timeout=self.busy_timeout_ms / 1000,
            isolation_level=None,
        )
        connection.row_factory = sqlite3.Row
        connection.create_function("ar_unicode_lower", 1,
            lambda value: None if value is None else str(value).lower(), deterministic=True)
        connection.execute(f"PRAGMA busy_timeout={self.busy_timeout_ms}")
        connection.execute("PRAGMA foreign_keys=ON")
        connection.execute("PRAGMA trusted_schema=OFF")
        connection.execute("PRAGMA synchronous=FULL")
        try:
            yield connection
        finally:
            connection.close()

    def _initialize(self) -> None:
        with self._connection() as connection:
            user_version = int(connection.execute("PRAGMA user_version").fetchone()[0])
            if user_version not in (
                0,
                1,
                2,
                3,
                PRODUCT_ARTIFACT_STORE_SCHEMA_VERSION,
            ):
                raise ProductArtifactError("artifact database schema is unsupported")
            mode = str(
                connection.execute("PRAGMA journal_mode=DELETE").fetchone()[0]
            ).lower()
            if mode != "delete":
                raise ProductArtifactError(
                    "artifact database must use DELETE journal mode"
                )
            if user_version == 0:
                self._create_schema(connection)
            elif user_version == 1:
                self._migrate_v1(connection)
            elif user_version == 2:
                self._migrate_v2(connection)
            elif user_version == 3:
                self._migrate_v3(connection)
            else:
                self._validate_current_schema(connection)
            self._ensure_reference_artifact_index(connection)
            self._validate_reference_artifact_index(connection)
            self._ensure_media_created_index(connection)
            self._validate_media_created_index(connection)
        if os.name != "nt":
            os.chmod(self.database_path, 0o600)

    @staticmethod
    def _validate_v1_schema(connection: sqlite3.Connection) -> None:
        try:
            connection.execute(
                "SELECT artifact_id,sha256,size_bytes,manifest_json,created_at_ns "
                "FROM product_artifacts LIMIT 0"
            )
            connection.execute(
                "SELECT reference_id,artifact_id,owner_kind,owner_id,purpose,"
                "created_at_ns,retain_until_ns "
                "FROM product_artifact_references LIMIT 0"
            )
            connection.execute(
                "SELECT artifact_id,manifest_json,deleted_at_ns "
                "FROM product_artifact_deletions LIMIT 0"
            )
        except sqlite3.DatabaseError as exc:
            raise ProductArtifactError(
                "artifact database version 1 schema is invalid"
            ) from exc

    @classmethod
    def _validate_v2_schema(cls, connection: sqlite3.Connection) -> None:
        cls._validate_v1_schema(connection)
        try:
            rows = connection.execute(
                "SELECT singleton,revision,typeof(revision) AS revision_type "
                "FROM product_artifact_inventory LIMIT 2"
            ).fetchall()
        except sqlite3.DatabaseError as exc:
            raise ProductArtifactError("artifact inventory schema is invalid") from exc
        if (
            len(rows) != 1
            or rows[0]["singleton"] != 1
            or rows[0]["revision_type"] != "integer"
            or isinstance(rows[0]["revision"], bool)
            or not isinstance(rows[0]["revision"], int)
            or rows[0]["revision"] < 1
        ):
            raise ProductArtifactError("artifact inventory state is invalid")

    @classmethod
    def _validate_v3_schema(cls, connection: sqlite3.Connection) -> None:
        cls._validate_v2_schema(connection)
        try:
            columns = connection.execute(
                "PRAGMA table_info(product_artifact_lineage)"
            ).fetchall()
            indexes = connection.execute(
                "PRAGMA index_list(product_artifact_lineage)"
            ).fetchall()
            child_index = connection.execute(
                "PRAGMA index_info(product_artifact_lineage_child)"
            ).fetchall()
            foreign_keys = connection.execute(
                "PRAGMA foreign_key_list(product_artifact_lineage)"
            ).fetchall()
            table_rows = connection.execute(
                "SELECT sql FROM sqlite_master "
                "WHERE type='table' AND name='product_artifact_lineage' LIMIT 2"
            ).fetchall()
        except sqlite3.DatabaseError as exc:
            raise ProductArtifactError("artifact lineage schema is invalid") from exc
        column_shape = tuple(
            (
                row["name"],
                str(row["type"]).upper(),
                int(row["notnull"]),
                int(row["pk"]),
            )
            for row in columns
        )
        index_shape = tuple(row["name"] for row in child_index)
        child_index_entries = tuple(
            row for row in indexes if row["name"] == "product_artifact_lineage_child"
        )
        foreign_key_shape = frozenset(
            (
                row["table"],
                row["from"],
                row["to"],
                row["on_update"],
                row["on_delete"],
                row["match"],
            )
            for row in foreign_keys
        )
        table_sql = (
            ""
            if len(table_rows) != 1 or not isinstance(table_rows[0]["sql"], str)
            else re.sub(r"\s+", "", table_rows[0]["sql"]).upper()
        )
        if (
            column_shape
            != (
                ("parent_artifact_id", "TEXT", 1, 1),
                ("child_artifact_id", "TEXT", 1, 2),
            )
            or index_shape != ("child_artifact_id", "parent_artifact_id")
            or len(child_index_entries) != 1
            or int(child_index_entries[0]["unique"]) != 0
            or child_index_entries[0]["origin"] != "c"
            or int(child_index_entries[0]["partial"]) != 0
            or foreign_key_shape
            != frozenset(
                {
                    (
                        "product_artifacts",
                        "parent_artifact_id",
                        "artifact_id",
                        "NO ACTION",
                        "NO ACTION",
                        "NONE",
                    ),
                    (
                        "product_artifacts",
                        "child_artifact_id",
                        "artifact_id",
                        "NO ACTION",
                        "NO ACTION",
                        "NONE",
                    ),
                }
            )
            or "CHECK(PARENT_ARTIFACT_ID<>CHILD_ARTIFACT_ID)" not in table_sql
            or "WITHOUTROWID" not in table_sql
        ):
            raise ProductArtifactError("artifact lineage schema is invalid")

    @staticmethod
    def _reject_legacy_curation_reference_collisions(
        connection: sqlite3.Connection,
    ) -> None:
        try:
            collision = connection.execute(
                "SELECT 1 FROM product_artifact_references "
                "WHERE owner_kind='curation' "
                "OR reference_id GLOB 'curation-pin:*' "
                "OR owner_id GLOB 'curation-owner:*' LIMIT 1"
            ).fetchone()
        except sqlite3.DatabaseError as exc:
            raise ProductArtifactError(
                "legacy artifact reference namespace could not be validated"
            ) from exc
        if collision is not None:
            raise ProductArtifactError(
                "legacy artifact references collide with the reserved curation namespace"
            )

    @staticmethod
    def _schema_column_shape(
        connection: sqlite3.Connection,
        table: str,
    ) -> tuple[tuple[str, str, int, int], ...]:
        return tuple(
            (
                str(row["name"]),
                str(row["type"]).upper(),
                int(row["notnull"]),
                int(row["pk"]),
            )
            for row in connection.execute(f"PRAGMA table_info({table})").fetchall()
        )

    @staticmethod
    def _schema_index_shape(
        connection: sqlite3.Connection,
        index: str,
    ) -> tuple[str, ...]:
        return tuple(
            str(row["name"])
            for row in connection.execute(f"PRAGMA index_info({index})").fetchall()
        )

    @staticmethod
    def _schema_foreign_key_shape(
        connection: sqlite3.Connection,
        table: str,
    ) -> frozenset[tuple[str, str, str, str]]:
        return frozenset(
            (
                str(row["table"]),
                str(row["from"]),
                str(row["to"]),
                str(row["on_delete"]),
            )
            for row in connection.execute(f"PRAGMA foreign_key_list({table})").fetchall()
        )

    @classmethod
    def _validate_current_schema(cls, connection: sqlite3.Connection) -> None:
        cls._validate_v3_schema(connection)
        expected_columns = {
            "product_artifact_curations": (
                ("principal_key", "TEXT", 1, 1),
                ("artifact_id", "TEXT", 1, 2),
                ("revision", "INTEGER", 1, 0),
                ("change_token", "TEXT", 1, 0),
                ("active", "INTEGER", 1, 0),
                ("tags_json", "BLOB", 1, 0),
                ("collections_json", "BLOB", 1, 0),
                ("notes", "TEXT", 1, 0),
                ("pinned", "INTEGER", 1, 0),
                ("updated_at_ns", "INTEGER", 1, 0),
            ),
            "product_artifact_curation_tags": (
                ("principal_key", "TEXT", 1, 1),
                ("tag_key", "TEXT", 1, 2),
                ("artifact_id", "TEXT", 1, 3),
                ("label", "TEXT", 1, 0),
            ),
            "product_artifact_curation_collections": (
                ("principal_key", "TEXT", 1, 1),
                ("collection_key", "TEXT", 1, 2),
                ("artifact_id", "TEXT", 1, 3),
                ("label", "TEXT", 1, 0),
            ),
            "product_artifact_curation_inventory": (
                ("principal_key", "TEXT", 1, 1),
                ("revision", "INTEGER", 1, 0),
            ),
            "product_artifact_curation_commands": (
                ("principal_key", "TEXT", 1, 1),
                ("command_id", "TEXT", 1, 2),
                ("request_sha256", "TEXT", 1, 0),
                ("receipt_json", "BLOB", 1, 0),
                ("created_at_ns", "INTEGER", 1, 0),
            ),
        }
        expected_indexes = {
            "product_artifact_curation_page": (
                "principal_key",
                "active",
                "pinned",
                "artifact_id",
            ),
            "product_artifact_curation_artifact": (
                "artifact_id",
                "principal_key",
            ),
            "product_artifact_curation_tag_owner": (
                "principal_key",
                "artifact_id",
                "tag_key",
            ),
            "product_artifact_curation_collection_owner": (
                "principal_key",
                "artifact_id",
                "collection_key",
            ),
            "product_artifact_curation_command_retention": (
                "principal_key",
                "created_at_ns",
                "command_id",
            ),
        }
        try:
            for table, shape in expected_columns.items():
                if cls._schema_column_shape(connection, table) != shape:
                    raise ProductArtifactError(
                        f"artifact curation table {table} is invalid"
                    )
            for index, shape in expected_indexes.items():
                if cls._schema_index_shape(connection, index) != shape:
                    raise ProductArtifactError(
                        f"artifact curation index {index} is invalid"
                    )
            if cls._schema_foreign_key_shape(
                connection,
                "product_artifact_curations",
            ) != frozenset(
                {("product_artifacts", "artifact_id", "artifact_id", "CASCADE")}
            ):
                raise ProductArtifactError("artifact curation foreign key is invalid")
            for table in (
                "product_artifact_curation_tags",
                "product_artifact_curation_collections",
            ):
                if cls._schema_foreign_key_shape(connection, table) != frozenset(
                    {
                        (
                            "product_artifact_curations",
                            "principal_key",
                            "principal_key",
                            "CASCADE",
                        ),
                        (
                            "product_artifact_curations",
                            "artifact_id",
                            "artifact_id",
                            "CASCADE",
                        ),
                    }
                ):
                    raise ProductArtifactError(
                        f"artifact curation child foreign key {table} is invalid"
                    )
            sql_rows = connection.execute(
                "SELECT name,sql FROM sqlite_master WHERE type='table' AND name IN "
                "('product_artifact_curations',"
                "'product_artifact_curation_tags',"
                "'product_artifact_curation_collections',"
                "'product_artifact_curation_inventory',"
                "'product_artifact_curation_commands')"
            ).fetchall()
        except sqlite3.DatabaseError as exc:
            raise ProductArtifactError("artifact curation schema is invalid") from exc
        normalized_sql = {
            str(row["name"]): re.sub(r"\s+", "", str(row["sql"] or "")).upper()
            for row in sql_rows
        }
        required_fragments = {
            "product_artifact_curations": (
                "WITHOUTROWID",
                "CHECK(ACTIVEIN(0,1))",
                "CHECK(PINNEDIN(0,1))",
                "ONDELETECASCADE",
            ),
            "product_artifact_curation_tags": (
                "WITHOUTROWID",
                "ONDELETECASCADE",
            ),
            "product_artifact_curation_collections": (
                "WITHOUTROWID",
                "ONDELETECASCADE",
            ),
            "product_artifact_curation_inventory": (
                "WITHOUTROWID",
                "CHECK(TYPEOF(REVISION)='INTEGER'ANDREVISION>=1)",
            ),
            "product_artifact_curation_commands": ("WITHOUTROWID",),
        }
        if set(normalized_sql) != set(required_fragments) or any(
            fragment not in normalized_sql[table]
            for table, fragments in required_fragments.items()
            for fragment in fragments
        ):
            raise ProductArtifactError("artifact curation schema SQL is invalid")

    @staticmethod
    def _ensure_reference_artifact_index(connection: sqlite3.Connection) -> None:
        connection.execute(
            "CREATE INDEX IF NOT EXISTS product_artifact_reference_artifact "
            "ON product_artifact_references("
            "artifact_id,created_at_ns,reference_id)"
        )

    @staticmethod
    def _validate_reference_artifact_index(
        connection: sqlite3.Connection,
    ) -> None:
        try:
            indexes = connection.execute(
                "PRAGMA index_list(product_artifact_references)"
            ).fetchall()
            columns = connection.execute(
                "PRAGMA index_info(product_artifact_reference_artifact)"
            ).fetchall()
        except sqlite3.DatabaseError as exc:
            raise ProductArtifactError("artifact reference index is invalid") from exc
        entries = tuple(
            row
            for row in indexes
            if row["name"] == "product_artifact_reference_artifact"
        )
        if (
            len(entries) != 1
            or int(entries[0]["unique"]) != 0
            or entries[0]["origin"] != "c"
            or int(entries[0]["partial"]) != 0
            or tuple(row["name"] for row in columns)
            != ("artifact_id", "created_at_ns", "reference_id")
        ):
            raise ProductArtifactError("artifact reference index is invalid")

    @staticmethod
    def _ensure_media_created_index(connection: sqlite3.Connection) -> None:
        connection.execute(
            "CREATE INDEX IF NOT EXISTS product_artifact_created "
            "ON product_artifacts(created_at_ns,artifact_id)"
        )

    @staticmethod
    def _validate_media_created_index(connection: sqlite3.Connection) -> None:
        try:
            indexes = connection.execute(
                "PRAGMA index_list(product_artifacts)"
            ).fetchall()
            columns = connection.execute(
                "PRAGMA index_xinfo(product_artifact_created)"
            ).fetchall()
        except sqlite3.DatabaseError as exc:
            raise ProductArtifactError("artifact creation index is invalid") from exc
        entries = tuple(
            row for row in indexes if row["name"] == "product_artifact_created"
        )
        key_columns = tuple(row for row in columns if int(row["key"]) == 1)
        if (
            len(entries) != 1
            or int(entries[0]["unique"]) != 0
            or entries[0]["origin"] != "c"
            or int(entries[0]["partial"]) != 0
            or tuple((row["name"], int(row["desc"])) for row in key_columns)
            != (("created_at_ns", 0), ("artifact_id", 0))
        ):
            raise ProductArtifactError("artifact creation index is invalid")

    @classmethod
    def _create_schema(cls, connection: sqlite3.Connection) -> None:
        connection.execute("BEGIN IMMEDIATE")
        try:
            observed_version = int(
                connection.execute("PRAGMA user_version").fetchone()[0]
            )
            if observed_version == PRODUCT_ARTIFACT_STORE_SCHEMA_VERSION:
                cls._validate_current_schema(connection)
                connection.execute("COMMIT")
                return
            if observed_version != 0:
                raise ProductArtifactError(
                    "artifact database schema changed during creation"
                )
            connection.execute(
                """
                CREATE TABLE product_artifacts (
                    artifact_id TEXT PRIMARY KEY,
                    sha256 TEXT NOT NULL UNIQUE,
                    size_bytes INTEGER NOT NULL CHECK (size_bytes > 0),
                    manifest_json BLOB NOT NULL,
                    created_at_ns INTEGER NOT NULL CHECK (created_at_ns > 0)
                )
                """
            )
            connection.execute(
                """
                CREATE TABLE product_artifact_references (
                    reference_id TEXT PRIMARY KEY,
                    artifact_id TEXT NOT NULL,
                    owner_kind TEXT NOT NULL,
                    owner_id TEXT NOT NULL,
                    purpose TEXT NOT NULL,
                    created_at_ns INTEGER NOT NULL CHECK (created_at_ns > 0),
                    retain_until_ns INTEGER,
                    FOREIGN KEY (artifact_id) REFERENCES product_artifacts(artifact_id)
                )
                """
            )
            connection.execute(
                """
                CREATE TABLE product_artifact_deletions (
                    artifact_id TEXT PRIMARY KEY,
                    manifest_json BLOB NOT NULL,
                    deleted_at_ns INTEGER NOT NULL CHECK (deleted_at_ns > 0)
                )
                """
            )
            connection.execute(
                "CREATE INDEX product_artifact_reference_owner "
                "ON product_artifact_references(owner_kind, owner_id, artifact_id)"
            )
            cls._create_inventory_table(connection)
            cls._create_lineage_table(connection)
            cls._create_curation_tables(connection)
            connection.execute(
                f"PRAGMA user_version={PRODUCT_ARTIFACT_STORE_SCHEMA_VERSION}"
            )
            cls._validate_current_schema(connection)
            connection.execute("COMMIT")
        except BaseException:
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            raise

    @classmethod
    def _migrate_v1(cls, connection: sqlite3.Connection) -> None:
        connection.execute("BEGIN IMMEDIATE")
        try:
            observed_version = int(
                connection.execute("PRAGMA user_version").fetchone()[0]
            )
            if observed_version == PRODUCT_ARTIFACT_STORE_SCHEMA_VERSION:
                cls._validate_current_schema(connection)
                connection.execute("COMMIT")
                return
            if observed_version != 1:
                raise ProductArtifactError(
                    "artifact database schema changed during migration"
                )
            cls._validate_v1_schema(connection)
            cls._reject_legacy_curation_reference_collisions(connection)
            cls._create_inventory_table(connection)
            cls._create_lineage_table(connection)
            cls._backfill_lineage(connection)
            cls._create_curation_tables(connection)
            connection.execute(
                f"PRAGMA user_version={PRODUCT_ARTIFACT_STORE_SCHEMA_VERSION}"
            )
            cls._validate_current_schema(connection)
            connection.execute("COMMIT")
        except BaseException:
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            raise

    @classmethod
    def _migrate_v2(cls, connection: sqlite3.Connection) -> None:
        connection.execute("BEGIN IMMEDIATE")
        try:
            observed_version = int(
                connection.execute("PRAGMA user_version").fetchone()[0]
            )
            if observed_version == PRODUCT_ARTIFACT_STORE_SCHEMA_VERSION:
                cls._validate_current_schema(connection)
                connection.execute("COMMIT")
                return
            if observed_version != 2:
                raise ProductArtifactError(
                    "artifact database schema changed during migration"
                )
            cls._validate_v2_schema(connection)
            cls._reject_legacy_curation_reference_collisions(connection)
            cls._create_lineage_table(connection)
            cls._backfill_lineage(connection)
            cls._create_curation_tables(connection)
            connection.execute(
                f"PRAGMA user_version={PRODUCT_ARTIFACT_STORE_SCHEMA_VERSION}"
            )
            cls._validate_current_schema(connection)
            connection.execute("COMMIT")
        except BaseException:
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            raise

    @classmethod
    def _migrate_v3(cls, connection: sqlite3.Connection) -> None:
        connection.execute("BEGIN IMMEDIATE")
        try:
            observed_version = int(
                connection.execute("PRAGMA user_version").fetchone()[0]
            )
            if observed_version == PRODUCT_ARTIFACT_STORE_SCHEMA_VERSION:
                cls._validate_current_schema(connection)
                connection.execute("COMMIT")
                return
            if observed_version != 3:
                raise ProductArtifactError(
                    "artifact database schema changed during migration"
                )
            cls._validate_v3_schema(connection)
            cls._reject_legacy_curation_reference_collisions(connection)
            cls._create_curation_tables(connection)
            connection.execute(
                f"PRAGMA user_version={PRODUCT_ARTIFACT_STORE_SCHEMA_VERSION}"
            )
            cls._validate_current_schema(connection)
            connection.execute("COMMIT")
        except BaseException:
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            raise

    @staticmethod
    def _create_inventory_table(connection: sqlite3.Connection) -> None:
        connection.execute(
            """
            CREATE TABLE product_artifact_inventory (
                singleton INTEGER PRIMARY KEY CHECK (singleton = 1),
                revision INTEGER NOT NULL
                    CHECK (typeof(revision) = 'integer' AND revision >= 1)
            )
            """
        )
        # Version 1 did not record collection history. Revision 1 is the
        # deterministic baseline for its complete current manifest set.
        connection.execute(
            "INSERT INTO product_artifact_inventory(singleton,revision) VALUES (1,1)"
        )

    @staticmethod
    def _create_lineage_table(connection: sqlite3.Connection) -> None:
        connection.execute(
            """
            CREATE TABLE product_artifact_lineage (
                parent_artifact_id TEXT NOT NULL,
                child_artifact_id TEXT NOT NULL,
                PRIMARY KEY (parent_artifact_id, child_artifact_id),
                CHECK (parent_artifact_id <> child_artifact_id),
                FOREIGN KEY (parent_artifact_id)
                    REFERENCES product_artifacts(artifact_id),
                FOREIGN KEY (child_artifact_id)
                    REFERENCES product_artifacts(artifact_id)
            ) WITHOUT ROWID
            """
        )
        connection.execute(
            "CREATE INDEX product_artifact_lineage_child "
            "ON product_artifact_lineage(child_artifact_id, parent_artifact_id)"
        )

    @staticmethod
    def _create_curation_tables(connection: sqlite3.Connection) -> None:
        connection.execute(
            """
            CREATE TABLE product_artifact_curations (
                principal_key TEXT NOT NULL,
                artifact_id TEXT NOT NULL,
                revision INTEGER NOT NULL
                    CHECK (typeof(revision) = 'integer' AND revision >= 1),
                change_token TEXT NOT NULL
                    CHECK (length(change_token) = 64),
                active INTEGER NOT NULL CHECK (active IN (0,1)),
                tags_json BLOB NOT NULL,
                collections_json BLOB NOT NULL,
                notes TEXT NOT NULL,
                pinned INTEGER NOT NULL CHECK (pinned IN (0,1)),
                updated_at_ns INTEGER NOT NULL
                    CHECK (typeof(updated_at_ns) = 'integer' AND updated_at_ns >= 1),
                PRIMARY KEY (principal_key, artifact_id),
                FOREIGN KEY (artifact_id) REFERENCES product_artifacts(artifact_id)
                    ON DELETE CASCADE
            ) WITHOUT ROWID
            """
        )
        connection.execute(
            """
            CREATE TABLE product_artifact_curation_tags (
                principal_key TEXT NOT NULL,
                tag_key TEXT NOT NULL,
                artifact_id TEXT NOT NULL,
                label TEXT NOT NULL,
                PRIMARY KEY (principal_key, tag_key, artifact_id),
                FOREIGN KEY (principal_key, artifact_id)
                    REFERENCES product_artifact_curations(principal_key, artifact_id)
                    ON DELETE CASCADE
            ) WITHOUT ROWID
            """
        )
        connection.execute(
            """
            CREATE TABLE product_artifact_curation_collections (
                principal_key TEXT NOT NULL,
                collection_key TEXT NOT NULL,
                artifact_id TEXT NOT NULL,
                label TEXT NOT NULL,
                PRIMARY KEY (principal_key, collection_key, artifact_id),
                FOREIGN KEY (principal_key, artifact_id)
                    REFERENCES product_artifact_curations(principal_key, artifact_id)
                    ON DELETE CASCADE
            ) WITHOUT ROWID
            """
        )
        connection.execute(
            """
            CREATE TABLE product_artifact_curation_inventory (
                principal_key TEXT NOT NULL PRIMARY KEY,
                revision INTEGER NOT NULL
                    CHECK (typeof(revision) = 'integer' AND revision >= 1)
            ) WITHOUT ROWID
            """
        )
        connection.execute(
            """
            CREATE TABLE product_artifact_curation_commands (
                principal_key TEXT NOT NULL,
                command_id TEXT NOT NULL,
                request_sha256 TEXT NOT NULL CHECK (length(request_sha256) = 64),
                receipt_json BLOB NOT NULL,
                created_at_ns INTEGER NOT NULL
                    CHECK (typeof(created_at_ns) = 'integer' AND created_at_ns >= 1),
                PRIMARY KEY (principal_key, command_id)
            ) WITHOUT ROWID
            """
        )
        connection.execute(
            "CREATE INDEX product_artifact_curation_page "
            "ON product_artifact_curations("
            "principal_key,active,pinned,artifact_id)"
        )
        connection.execute(
            "CREATE INDEX product_artifact_curation_artifact "
            "ON product_artifact_curations(artifact_id,principal_key)"
        )
        connection.execute(
            "CREATE INDEX product_artifact_curation_tag_owner "
            "ON product_artifact_curation_tags("
            "principal_key,artifact_id,tag_key)"
        )
        connection.execute(
            "CREATE INDEX product_artifact_curation_collection_owner "
            "ON product_artifact_curation_collections("
            "principal_key,artifact_id,collection_key)"
        )
        connection.execute(
            "CREATE INDEX product_artifact_curation_command_retention "
            "ON product_artifact_curation_commands("
            "principal_key,created_at_ns DESC,command_id DESC)"
        )

    @classmethod
    def _backfill_lineage(cls, connection: sqlite3.Connection) -> None:
        cursor = connection.execute(
            "SELECT * FROM product_artifacts ORDER BY artifact_id COLLATE BINARY"
        )
        while rows := cursor.fetchmany(MAX_ARTIFACT_DIRECTORY_PAGE):
            for row in rows:
                manifest = cls._manifest_from_row(row)
                try:
                    connection.executemany(
                        "INSERT INTO product_artifact_lineage "
                        "(parent_artifact_id,child_artifact_id) VALUES (?,?)",
                        (
                            (parent_artifact_id, manifest.artifact_id)
                            for parent_artifact_id in manifest.parent_artifact_ids
                        ),
                    )
                except sqlite3.IntegrityError as exc:
                    raise ProductArtifactIntegrityError(
                        "stored artifact lineage is invalid"
                    ) from exc

    @staticmethod
    def _advance_inventory_revision(connection: sqlite3.Connection) -> None:
        changed = connection.execute(
            "UPDATE product_artifact_inventory SET revision=revision+1 "
            "WHERE singleton=1 AND revision < 9223372036854775807"
        ).rowcount
        if changed != 1:
            raise ProductArtifactIntegrityError(
                "artifact inventory revision is missing or exhausted"
            )

    def _target(self, digest: str) -> Path:
        return self.blob_root / digest[:2] / digest

    @staticmethod
    def _decode_manifest_blob(value: Any) -> ProductArtifactManifest:
        try:
            raw = bytes(value)
            if len(raw) > MAX_ARTIFACT_MANIFEST_BYTES:
                raise ValueError("stored manifest is too large")
            decoded = json.loads(raw.decode("utf-8"))
            return ProductArtifactManifest.from_dict(decoded)
        except (TypeError, ValueError, UnicodeError, json.JSONDecodeError) as exc:
            raise ProductArtifactIntegrityError(
                "stored artifact manifest is invalid"
            ) from exc

    @classmethod
    def _manifest_from_row(cls, row: sqlite3.Row) -> ProductArtifactManifest:
        manifest = cls._decode_manifest_blob(row["manifest_json"])
        if (
            manifest.artifact_id != row["artifact_id"]
            or manifest.sha256 != row["sha256"]
            or manifest.size_bytes != row["size_bytes"]
        ):
            raise ProductArtifactIntegrityError("artifact row and manifest disagree")
        return manifest

    @staticmethod
    def _replace_lineage_edges(
        connection: sqlite3.Connection,
        manifest: ProductArtifactManifest,
    ) -> None:
        connection.execute(
            "DELETE FROM product_artifact_lineage WHERE child_artifact_id=?",
            (manifest.artifact_id,),
        )
        try:
            connection.executemany(
                "INSERT INTO product_artifact_lineage "
                "(parent_artifact_id,child_artifact_id) VALUES (?,?)",
                (
                    (parent_artifact_id, manifest.artifact_id)
                    for parent_artifact_id in manifest.parent_artifact_ids
                ),
            )
        except sqlite3.IntegrityError as exc:
            raise ProductArtifactIntegrityError(
                "artifact lineage could not be indexed"
            ) from exc

    def put_bytes(
        self,
        content: bytes,
        *,
        media_type: str,
        producer: str,
        operation_id: str | None = None,
        job_id: str | None = None,
        parent_artifact_ids: Sequence[str] = (),
        provenance: Mapping[str, Any] | None = None,
        metadata: Mapping[str, Any] | None = None,
        created_at_ns: int | None = None,
        cancel_check: Callable[[], bool] | None = None,
    ) -> ProductArtifactManifest:
        if not isinstance(content, bytes):
            raise TypeError("content must be bytes")
        if not content or len(content) > self.max_artifact_bytes:
            raise ValueError("artifact bytes are empty or exceed the configured limit")
        manifest, _created = self._put_stream(
            stream_factory=lambda: _BytesReader(content),
            expected_size=len(content),
            media_type=media_type,
            producer=producer,
            operation_id=operation_id,
            job_id=job_id,
            parent_artifact_ids=parent_artifact_ids,
            provenance=provenance,
            metadata=metadata,
            created_at_ns=created_at_ns,
            cancel_check=cancel_check,
            expected_sha256=None,
            expected_size_bytes=None,
        )
        return manifest

    def put_file(
        self,
        source: str | Path,
        *,
        media_type: str,
        producer: str,
        operation_id: str | None = None,
        job_id: str | None = None,
        parent_artifact_ids: Sequence[str] = (),
        provenance: Mapping[str, Any] | None = None,
        metadata: Mapping[str, Any] | None = None,
        created_at_ns: int | None = None,
        cancel_check: Callable[[], bool] | None = None,
        expected_sha256: str | None = None,
        expected_size_bytes: int | None = None,
    ) -> ProductArtifactManifest:
        manifest, _created = self.ensure_file(
            source,
            media_type=media_type,
            producer=producer,
            operation_id=operation_id,
            job_id=job_id,
            parent_artifact_ids=parent_artifact_ids,
            provenance=provenance,
            metadata=metadata,
            created_at_ns=created_at_ns,
            cancel_check=cancel_check,
            expected_sha256=expected_sha256,
            expected_size_bytes=expected_size_bytes,
        )
        return manifest

    def ensure_file(
        self,
        source: str | Path,
        *,
        media_type: str,
        producer: str,
        operation_id: str | None = None,
        job_id: str | None = None,
        parent_artifact_ids: Sequence[str] = (),
        provenance: Mapping[str, Any] | None = None,
        metadata: Mapping[str, Any] | None = None,
        created_at_ns: int | None = None,
        cancel_check: Callable[[], bool] | None = None,
        expected_sha256: str | None = None,
        expected_size_bytes: int | None = None,
    ) -> tuple[ProductArtifactManifest, bool]:
        """Import a real file and report whether its manifest row was created."""

        path = Path(source)
        info = path.lstat()
        mode = info.st_mode
        if stat.S_ISLNK(mode) or not stat.S_ISREG(mode):
            raise ValueError("artifact source must be a real regular file")
        size = info.st_size
        if size < 1 or size > self.max_artifact_bytes:
            raise ValueError("artifact file is empty or exceeds the configured limit")
        open_flags = (
            os.O_RDONLY
            | getattr(os, "O_NOFOLLOW", 0)
            | getattr(os, "O_BINARY", 0)
        )

        def _open_regular_nofollow():
            fd = os.open(path, open_flags)
            try:
                opened_stat = os.fstat(fd)
                if not stat.S_ISREG(opened_stat.st_mode):
                    raise ValueError("artifact source must be a real regular file")
                if opened_stat.st_size != size:
                    raise ValueError("artifact source changed while opening")
                return os.fdopen(fd, "rb")
            except BaseException:
                os.close(fd)
                raise

        return self._put_stream(
            stream_factory=_open_regular_nofollow,
            expected_size=size,
            media_type=media_type,
            producer=producer,
            operation_id=operation_id,
            job_id=job_id,
            parent_artifact_ids=parent_artifact_ids,
            provenance=provenance,
            metadata=metadata,
            created_at_ns=created_at_ns,
            cancel_check=cancel_check,
            expected_sha256=expected_sha256,
            expected_size_bytes=expected_size_bytes,
        )

    def _put_stream(
        self,
        *,
        stream_factory: Any,
        expected_size: int,
        media_type: str,
        producer: str,
        operation_id: str | None,
        job_id: str | None,
        parent_artifact_ids: Sequence[str],
        provenance: Mapping[str, Any] | None,
        metadata: Mapping[str, Any] | None,
        created_at_ns: int | None,
        cancel_check: Callable[[], bool] | None,
        expected_sha256: str | None,
        expected_size_bytes: int | None,
    ) -> tuple[ProductArtifactManifest, bool]:
        if not callable(stream_factory):
            raise TypeError("stream_factory must be callable")
        if cancel_check is not None and not callable(cancel_check):
            raise TypeError("cancel_check must be callable or null")
        if cancel_check is not None and cancel_check():
            raise ProductArtifactCancellationError("artifact import was cancelled")
        expected = _positive(expected_size, "expected_size")
        if expected > self.max_artifact_bytes:
            raise ValueError("artifact exceeds the configured limit")
        if expected_sha256 is not None and (
            not isinstance(expected_sha256, str)
            or _SHA256.fullmatch(expected_sha256) is None
        ):
            raise ValueError("expected_sha256 must be lowercase SHA-256")
        declared_size = (
            None
            if expected_size_bytes is None
            else _positive(expected_size_bytes, "expected_size_bytes")
        )
        if declared_size is not None and declared_size > self.max_artifact_bytes:
            raise ValueError("expected_size_bytes exceeds the configured limit")
        if declared_size is not None and declared_size != expected:
            raise ProductArtifactConflict("artifact size differs from expected_size_bytes")
        _media_type(media_type)
        _opaque_id(producer, "producer")
        if operation_id is not None:
            _opaque_id(operation_id, "operation_id")
        if job_id is not None:
            _opaque_id(job_id, "job_id")
        parents = tuple(parent_artifact_ids)
        if len(parents) > MAX_ARTIFACT_PARENTS or len(set(parents)) != len(parents):
            raise ValueError("parent artifacts are duplicate or exceed their bound")
        for parent in parents:
            _artifact_id(parent)
        normalized_provenance = _json_mapping(
            {} if provenance is None else provenance,
            "provenance",
        )
        normalized_metadata = _json_mapping(
            {} if metadata is None else metadata,
            "metadata",
        )
        created = (
            time.time_ns()
            if created_at_ns is None
            else _positive(created_at_ns, "created_at_ns")
        )
        if parents:
            with self._connection() as connection:
                for parent in parents:
                    if (
                        connection.execute(
                            "SELECT 1 FROM product_artifacts WHERE artifact_id=?",
                            (parent,),
                        ).fetchone()
                        is None
                    ):
                        raise ProductArtifactConflict("parent artifact is missing")
        from .artifact_staging import ImportStaging
        from .artifact_budget import category_for
        staging = ImportStaging(self, expected, category=category_for(media_type, producer))
        temporary = staging.path
        digest = hashlib.sha256()
        observed_size = 0
        installed_new_blob = False
        target: Path | None = None
        manifest: ProductArtifactManifest | None = None
        try:
            with staging.output as output, stream_factory() as source:
                while True:
                    if cancel_check is not None and cancel_check():
                        raise ProductArtifactCancellationError(
                            "artifact import was cancelled"
                        )
                    chunk = source.read(ARTIFACT_TRANSFER_CHUNK_BYTES)
                    if not chunk:
                        break
                    if not isinstance(chunk, bytes):
                        raise TypeError("artifact stream must yield bytes")
                    observed_size += len(chunk)
                    if observed_size > self.max_artifact_bytes:
                        raise ValueError("artifact exceeds the configured limit")
                    if observed_size > expected:
                        raise ProductArtifactConflict("artifact source grew while being imported")
                    digest.update(chunk)
                    output.write(chunk)
                output.flush()
                os.fsync(output.fileno())
            if cancel_check is not None and cancel_check():
                raise ProductArtifactCancellationError("artifact import was cancelled")
            if observed_size != expected:
                raise ProductArtifactConflict(
                    "artifact source changed while being imported"
                )
            sha256 = digest.hexdigest()
            if expected_sha256 is not None and sha256 != expected_sha256:
                raise ProductArtifactConflict(
                    "artifact content differs from expected_sha256"
                )
            artifact_id = f"sha256:{sha256}"
            target = self._target(sha256)
            target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            manifest = ProductArtifactManifest(
                schema_version=PRODUCT_ARTIFACT_SCHEMA_VERSION,
                artifact_id=artifact_id,
                sha256=sha256,
                size_bytes=observed_size,
                media_type=media_type,
                created_at_ns=created,
                relative_path=f"blobs/sha256/{sha256[:2]}/{sha256}",
                producer=producer,
                operation_id=operation_id,
                job_id=job_id,
                parent_artifact_ids=parents,
                provenance=normalized_provenance,
                metadata=normalized_metadata,
            )
            manifest_json = _canonical_json(manifest.as_dict())
            # S2-P2-01: an existing blob is hashed before the write transaction; inside it only its
            # exact stat identity is rechecked, so a multi-GB hash never holds the SQLite write lock.
            for _attempt in range(_BLOB_VERIFY_ATTEMPTS):
                verified_identity = self._verify_existing_blob(
                    target, manifest, cancel_check=cancel_check,
                )
                try:
                    with self._connection() as connection:
                        connection.execute("BEGIN IMMEDIATE")
                        try:
                            for parent in parents:
                                if (
                                    connection.execute(
                                        "SELECT 1 FROM product_artifacts WHERE artifact_id=?",
                                        (parent,),
                                    ).fetchone()
                                    is None
                                ):
                                    raise ProductArtifactConflict(
                                        "parent artifact is missing"
                                    )
                            if cancel_check is not None and cancel_check():
                                raise ProductArtifactCancellationError(
                                    "artifact import was cancelled"
                                )
                            current_identity = self._regular_blob_identity(
                                target, "artifact blob target is not a regular file",
                            )
                            if current_identity != verified_identity:
                                # Another writer installed or replaced the blob after it was
                                # verified; verify the current one again outside this lock.
                                raise _BlobIdentityChanged()
                            if current_identity is None:
                                os.replace(temporary, target)
                                installed_new_blob = True
                                if os.name != "nt":
                                    os.chmod(target, 0o400 if self.read_only_blobs else 0o600)
                                self._fsync_directory(target.parent)
                            existing = connection.execute(
                                "SELECT * FROM product_artifacts WHERE artifact_id=?",
                                (artifact_id,),
                            ).fetchone()
                            if existing is None:
                                connection.execute(
                                    "INSERT INTO product_artifacts "
                                    "(artifact_id,sha256,size_bytes,manifest_json,created_at_ns) "
                                    "VALUES (?,?,?,?,?)",
                                    (
                                        artifact_id,
                                        sha256,
                                        observed_size,
                                        manifest_json,
                                        created,
                                    ),
                                )
                                accepted = manifest
                                inserted = True
                            else:
                                accepted = self._manifest_from_row(existing)
                                inserted = False
                                comparable = {
                                    **manifest.as_dict(),
                                    "created_at_ns": accepted.created_at_ns,
                                }
                                if comparable != accepted.as_dict():
                                    raise ProductArtifactConflict(
                                        "content already exists with different immutable metadata"
                                    )
                            self._replace_lineage_edges(connection, accepted)
                            if inserted:
                                self._advance_inventory_revision(connection)
                            connection.execute(
                                "DELETE FROM product_artifact_deletions WHERE artifact_id=?",
                                (artifact_id,),
                            )
                            if cancel_check is not None and cancel_check():
                                raise ProductArtifactCancellationError(
                                    "artifact import was cancelled"
                                )
                            # Swap reservation for manifest usage under the same write lock.
                            staging.retire_under_guard()
                            connection.execute("COMMIT")
                            return accepted, inserted
                        except BaseException:
                            if connection.in_transaction:
                                connection.execute("ROLLBACK")
                            raise
                except _BlobIdentityChanged:
                    continue
                except BaseException as import_error:
                    if installed_new_blob and target is not None and manifest is not None:
                        try:
                            self._rollback_new_blob(target, manifest)
                        except BaseException as cleanup_error:
                            cleanup_error.add_note(
                                "artifact import also failed before rollback cleanup"
                            )
                            raise cleanup_error from import_error
                    raise
            raise ProductArtifactIntegrityError(
                "existing artifact blob kept changing during verification"
            )
        finally:
            staging.close()

    @classmethod
    def _regular_blob_identity(
        cls,
        target: Path,
        unsafe_message: str,
    ) -> tuple[int, int, int, int, int] | None:
        """The exact stat identity of a regular blob, None when it is absent; links and others are refused."""
        try:
            metadata = target.lstat()
        except FileNotFoundError:
            return None
        if stat.S_ISLNK(metadata.st_mode) or not stat.S_ISREG(metadata.st_mode):
            raise ProductArtifactIntegrityError(unsafe_message)
        return cls._blob_stat_identity(metadata)

    def _verify_existing_blob(
        self,
        target: Path,
        manifest: ProductArtifactManifest,
        *,
        cancel_check: Callable[[], bool] | None = None,
    ) -> tuple[int, int, int, int, int] | None:
        """S2-P2-01: verify an existing blob without holding the database write lock.

        Returns the verified stat identity (None when no blob exists yet). The caller rechecks
        that identity inside its write transaction, which is a stat, never a read of the blob.
        A cached proof for this exact identity is reused.
        """
        identity = self._regular_blob_identity(target, "artifact blob target is not a regular file")
        if identity is None:
            return None
        if identity[2] != manifest.size_bytes:
            raise ProductArtifactIntegrityError("existing artifact blob failed verification")
        if self._cached_blob_is_verified(manifest, identity):
            return identity
        try:
            observed_sha256 = self._hash_file(target, cancel_check=cancel_check)
        except FileNotFoundError:
            # Removed after the stat: the caller's locked recheck installs it or retries.
            return None
        if observed_sha256 != manifest.sha256:
            raise ProductArtifactIntegrityError("existing artifact blob failed verification")
        # The identity is the one taken before the read: a blob changed while it was read no
        # longer matches it, so the caller's recheck sends it back here instead of trusting it.
        return identity

    def _rollback_new_blob(
        self,
        target: Path,
        manifest: ProductArtifactManifest,
    ) -> None:
        """Remove only a blob installed by a failed, still-unreferenced import.

        S2-P2-01: the blob is hashed before the write transaction; inside it only its exact stat
        identity is rechecked. This cleanup runs because an import failed or was cancelled, so it
        takes no cancellation check of its own: stopping it would leave an unreferenced blob behind.
        """

        unsafe = "artifact rollback target is unsafe"
        for _attempt in range(_BLOB_VERIFY_ATTEMPTS):
            identity = self._regular_blob_identity(target, unsafe)
            try:
                matches = identity is not None and (
                    identity[2] == manifest.size_bytes
                    and self._hash_file(target) == manifest.sha256
                )
            except FileNotFoundError:
                # Removed after the stat: the locked recheck below finds it gone or retries.
                identity = None
                matches = False
            with self._connection() as connection:
                connection.execute("BEGIN IMMEDIATE")
                try:
                    if (
                        connection.execute(
                            "SELECT 1 FROM product_artifacts WHERE artifact_id=?",
                            (manifest.artifact_id,),
                        ).fetchone()
                        is not None
                    ):
                        connection.execute("COMMIT")
                        return
                    current = self._regular_blob_identity(target, unsafe)
                    if current is None:
                        connection.execute("COMMIT")
                        return
                    if current != identity:
                        connection.execute("ROLLBACK")
                        continue
                    if not matches:
                        raise ProductArtifactIntegrityError(
                            "artifact rollback target differs from the installed blob"
                        )
                    target.unlink()
                    self._fsync_directory(target.parent)
                    connection.execute("COMMIT")
                    return
                except BaseException:
                    if connection.in_transaction:
                        connection.execute("ROLLBACK")
                    raise
        raise ProductArtifactIntegrityError(
            "artifact rollback target kept changing during verification"
        )

    @staticmethod
    def _hash_file(
        path: Path,
        *,
        cancel_check: Callable[[], bool] | None = None,
    ) -> str:
        if cancel_check is not None and not callable(cancel_check):
            raise TypeError("cancel_check must be callable or null")
        digest = hashlib.sha256()
        with path.open("rb") as stream:
            while True:
                if cancel_check is not None and cancel_check():
                    raise ProductArtifactCancellationError(
                        "artifact verification was cancelled"
                    )
                chunk = stream.read(ARTIFACT_TRANSFER_CHUNK_BYTES)
                if not chunk:
                    break
                digest.update(chunk)
        return digest.hexdigest()

    @staticmethod
    def _fsync_directory(path: Path) -> None:
        if os.name == "nt":
            return
        descriptor = os.open(path, os.O_RDONLY)
        try:
            os.fsync(descriptor)
        finally:
            os.close(descriptor)

    def get(self, artifact_id: str) -> ProductArtifactManifest | None:
        normalized = _artifact_id(artifact_id)
        with self._connection() as connection:
            row = connection.execute(
                "SELECT * FROM product_artifacts WHERE artifact_id=?", (normalized,)
            ).fetchone()
            return None if row is None else self._manifest_from_row(row)

    def require(self, artifact_id: str) -> ProductArtifactManifest:
        manifest = self.get(artifact_id)
        if manifest is None:
            raise KeyError("artifact is missing")
        return manifest

    @staticmethod
    def _curation_principal_key(principal_id: str) -> str:
        if (
            not isinstance(principal_id, str)
            or not principal_id
            or "\x00" in principal_id
            or len(principal_id.encode("utf-8")) > 256
        ):
            raise ValueError("curation principal identity is invalid")
        return hashlib.sha256(
            b"agent-rocko.artifact-curation.principal\0"
            + principal_id.encode("utf-8")
        ).hexdigest()

    @staticmethod
    def _curation_reference_identity(
        principal_key: str,
        artifact_id: str,
    ) -> tuple[str, str]:
        normalized_artifact = _artifact_id(artifact_id)
        if not isinstance(principal_key, str) or _SHA256.fullmatch(principal_key) is None:
            raise ProductArtifactIntegrityError("curation principal key is invalid")
        material = principal_key.encode("ascii") + b"\0" + normalized_artifact.encode(
            "ascii"
        )
        reference_digest = hashlib.sha256(
            b"agent-rocko.artifact-curation.reference\0" + material
        ).hexdigest()
        owner_digest = hashlib.sha256(
            b"agent-rocko.artifact-curation.owner\0" + material
        ).hexdigest()
        return (
            f"curation-pin:{reference_digest}",
            f"curation-owner:{owner_digest}",
        )

    @staticmethod
    def _curation_command_key(command_id: str) -> str:
        normalized = validate_artifact_curation_idempotency_key(command_id)
        return hashlib.sha256(
            b"agent-rocko.artifact-curation.command\0"
            + normalized.encode("ascii")
        ).hexdigest()

    @staticmethod
    def _curation_inventory_revision(
        connection: sqlite3.Connection,
        principal_key: str,
    ) -> int:
        row = connection.execute(
            "SELECT revision,typeof(revision) AS revision_type "
            "FROM product_artifact_curation_inventory WHERE principal_key=?",
            (principal_key,),
        ).fetchone()
        if row is None:
            return 0
        revision = row["revision"]
        if (
            row["revision_type"] != "integer"
            or isinstance(revision, bool)
            or not isinstance(revision, int)
            or revision < 1
        ):
            raise ProductArtifactIntegrityError(
                "artifact curation inventory state is invalid"
            )
        return revision

    @staticmethod
    def _artifact_inventory_revision_in_connection(
        connection: sqlite3.Connection,
    ) -> int:
        rows = connection.execute(
            "SELECT revision,typeof(revision) AS revision_type "
            "FROM product_artifact_inventory WHERE singleton=1 LIMIT 2"
        ).fetchall()
        if (
            len(rows) != 1
            or rows[0]["revision_type"] != "integer"
            or isinstance(rows[0]["revision"], bool)
            or not isinstance(rows[0]["revision"], int)
            or rows[0]["revision"] < 1
        ):
            raise ProductArtifactIntegrityError("artifact inventory state is invalid")
        return int(rows[0]["revision"])

    @staticmethod
    def _curation_check_cancel(cancel_check: Callable[[], bool] | None) -> None:
        if cancel_check is not None and not callable(cancel_check):
            raise TypeError("cancel_check must be callable or null")
        if cancel_check is not None and cancel_check():
            raise ProductArtifactCancellationError("artifact curation was cancelled")

    @staticmethod
    def _curation_labels_blob(labels: Sequence[str]) -> bytes:
        return _curation_json(list(labels), maximum=64 * 1024)

    @classmethod
    def _curation_state_from_row(
        cls,
        artifact_id: str,
        row: sqlite3.Row | Mapping[str, Any] | None,
        *,
        prefix: str = "",
    ) -> ArtifactCurationState:
        normalized_artifact = _artifact_id(artifact_id)
        if row is None:
            return ArtifactCurationState.absent(normalized_artifact)
        try:
            tags_blob = row[f"{prefix}tags_json"]
            collections_blob = row[f"{prefix}collections_json"]
            if not isinstance(tags_blob, bytes) or not isinstance(collections_blob, bytes):
                raise TypeError("curation labels are not encoded bytes")
            if len(tags_blob) > 64 * 1024 or len(collections_blob) > 64 * 1024:
                raise ValueError("curation label encoding exceeds its bound")
            tags_raw = json.loads(tags_blob.decode("utf-8"))
            collections_raw = json.loads(collections_blob.decode("utf-8"))
            if not isinstance(tags_raw, list) or not isinstance(collections_raw, list):
                raise TypeError("curation labels are not lists")
            revision = row[f"{prefix}revision"]
            updated_at_ns = row[f"{prefix}updated_at_ns"]
            active = row[f"{prefix}active"]
            pinned = row[f"{prefix}pinned"]
            if (
                isinstance(revision, bool)
                or not isinstance(revision, int)
                or revision < 1
                or isinstance(updated_at_ns, bool)
                or not isinstance(updated_at_ns, int)
                or updated_at_ns < 1
                or active not in (0, 1)
                or pinned not in (0, 1)
            ):
                raise ValueError("curation scalar state is invalid")
            desired = ArtifactCurationDesired(
                tags=tuple(tags_raw),
                collections=tuple(collections_raw),
                notes=row[f"{prefix}notes"],
                pinned=bool(pinned),
            )
            if cls._curation_labels_blob(desired.tags) != tags_blob or (
                cls._curation_labels_blob(desired.collections) != collections_blob
            ):
                raise ValueError("curation labels are not canonically encoded")
            if bool(active) != desired.present:
                raise ValueError("curation active state disagrees with its values")
            state = ArtifactCurationState(
                artifact_id=normalized_artifact,
                revision=revision,
                change_token=row[f"{prefix}change_token"],
                desired=desired,
                updated_at_ns=updated_at_ns,
            )
        except (KeyError, TypeError, UnicodeError, ValueError) as exc:
            raise ProductArtifactIntegrityError(
                "stored artifact curation is invalid"
            ) from exc
        return state

    @classmethod
    def _validate_curation_pin_row(
        cls,
        row: sqlite3.Row | Mapping[str, Any] | None,
        *,
        principal_key: str,
        artifact_id: str,
        pinned: bool,
        prefix: str = "",
    ) -> None:
        reference_id, owner_id = cls._curation_reference_identity(
            principal_key,
            artifact_id,
        )
        if row is None:
            observed_reference = None
        elif isinstance(row, Mapping):
            observed_reference = row.get(f"{prefix}reference_id")
        else:
            observed_reference = row[f"{prefix}reference_id"]
        if not pinned:
            if observed_reference is not None:
                raise ProductArtifactIntegrityError(
                    "unpinned curation retains a pin reference"
                )
            return
        if row is None or observed_reference != reference_id:
            raise ProductArtifactIntegrityError("pinned curation reference is missing")
        values = (
            row[f"{prefix}reference_artifact_id"],
            row[f"{prefix}owner_kind"],
            row[f"{prefix}owner_id"],
            row[f"{prefix}purpose"],
            row[f"{prefix}retain_until_ns"],
        )
        if values != (artifact_id, "curation", owner_id, "pin", None):
            raise ProductArtifactIntegrityError("curation pin reference is invalid")

    @classmethod
    def _curation_row_with_pin(
        cls,
        connection: sqlite3.Connection,
        principal_key: str,
        artifact_id: str,
    ) -> sqlite3.Row | None:
        reference_id, _owner_id = cls._curation_reference_identity(
            principal_key,
            artifact_id,
        )
        return connection.execute(
            "SELECT c.*,r.reference_id AS pin_reference_id,"
            "r.artifact_id AS pin_reference_artifact_id,"
            "r.owner_kind AS pin_owner_kind,r.owner_id AS pin_owner_id,"
            "r.purpose AS pin_purpose,r.retain_until_ns AS pin_retain_until_ns "
            "FROM product_artifact_curations AS c "
            "LEFT JOIN product_artifact_references AS r ON r.reference_id=? "
            "WHERE c.principal_key=? AND c.artifact_id=?",
            (reference_id, principal_key, artifact_id),
        ).fetchone()

    @classmethod
    def _validated_current_curation(
        cls,
        connection: sqlite3.Connection,
        principal_key: str,
        artifact_id: str,
    ) -> ArtifactCurationState:
        row = cls._curation_row_with_pin(connection, principal_key, artifact_id)
        state = cls._curation_state_from_row(artifact_id, row)
        if row is None:
            reference_id, _owner_id = cls._curation_reference_identity(
                principal_key,
                artifact_id,
            )
            if connection.execute(
                "SELECT 1 FROM product_artifact_references WHERE reference_id=?",
                (reference_id,),
            ).fetchone() is not None:
                raise ProductArtifactIntegrityError(
                    "absent curation retains a pin reference"
                )
        else:
            cls._validate_curation_pin_row(
                {
                    "reference_id": row["pin_reference_id"],
                    "reference_artifact_id": row["pin_reference_artifact_id"],
                    "owner_kind": row["pin_owner_kind"],
                    "owner_id": row["pin_owner_id"],
                    "purpose": row["pin_purpose"],
                    "retain_until_ns": row["pin_retain_until_ns"],
                },
                principal_key=principal_key,
                artifact_id=artifact_id,
                pinned=state.desired.pinned,
            )
        return state

    def get_curation(
        self,
        principal_id: str,
        artifact_id: str,
        *,
        cancel_check: Callable[[], bool] | None = None,
    ) -> ArtifactCurationState:
        principal_key = self._curation_principal_key(principal_id)
        normalized_artifact = _artifact_id(artifact_id)
        self._curation_check_cancel(cancel_check)
        with self._connection() as connection:
            connection.execute("BEGIN")
            try:
                if connection.execute(
                    "SELECT 1 FROM product_artifacts WHERE artifact_id=?",
                    (normalized_artifact,),
                ).fetchone() is None:
                    raise KeyError("artifact is missing")
                state = self._validated_current_curation(
                    connection,
                    principal_key,
                    normalized_artifact,
                )
                self._curation_check_cancel(cancel_check)
                connection.execute("COMMIT")
            except BaseException:
                if connection.in_transaction:
                    connection.execute("ROLLBACK")
                raise
        return state

    @staticmethod
    def _assert_expected_curation(
        current: ArtifactCurationState,
        *,
        expected_revision: int,
        expected_change_token: str,
    ) -> None:
        if (
            current.revision != expected_revision
            or current.change_token != expected_change_token
        ):
            raise ProductArtifactConflict(
                "artifact curation revision or change token is stale"
            )

    @classmethod
    def _transition_curation_pin(
        cls,
        connection: sqlite3.Connection,
        *,
        principal_key: str,
        artifact_id: str,
        was_pinned: bool,
        pinned: bool,
        changed_at_ns: int,
    ) -> tuple[bool, bool]:
        reference_id, owner_id = cls._curation_reference_identity(
            principal_key,
            artifact_id,
        )
        row = connection.execute(
            "SELECT * FROM product_artifact_references WHERE reference_id=?",
            (reference_id,),
        ).fetchone()
        if was_pinned:
            cls._validate_curation_pin_row(
                None
                if row is None
                else {
                    "reference_id": row["reference_id"],
                    "reference_artifact_id": row["artifact_id"],
                    "owner_kind": row["owner_kind"],
                    "owner_id": row["owner_id"],
                    "purpose": row["purpose"],
                    "retain_until_ns": row["retain_until_ns"],
                },
                principal_key=principal_key,
                artifact_id=artifact_id,
                pinned=True,
            )
        elif row is not None:
            raise ProductArtifactIntegrityError(
                "artifact curation has an unowned pin reference"
            )
        if was_pinned == pinned:
            return False, False
        if pinned:
            connection.execute(
                "INSERT INTO product_artifact_references "
                "(reference_id,artifact_id,owner_kind,owner_id,purpose,"
                "created_at_ns,retain_until_ns) VALUES (?,?,?,?,?,?,NULL)",
                (
                    reference_id,
                    artifact_id,
                    "curation",
                    owner_id,
                    "pin",
                    changed_at_ns,
                ),
            )
            return True, False
        deleted = connection.execute(
            "DELETE FROM product_artifact_references WHERE reference_id=? "
            "AND artifact_id=? AND owner_kind='curation' AND owner_id=? "
            "AND purpose='pin' AND retain_until_ns IS NULL",
            (reference_id, artifact_id, owner_id),
        ).rowcount
        if deleted != 1:
            raise ProductArtifactIntegrityError(
                "artifact curation pin reference could not be released"
            )
        return False, True

    @staticmethod
    def _next_curation_inventory_revision(
        connection: sqlite3.Connection,
        principal_key: str,
    ) -> int:
        current = ProductArtifactStore._curation_inventory_revision(
            connection,
            principal_key,
        )
        if current >= _MAX_SQLITE_INTEGER:
            raise ProductArtifactError("artifact curation revision is exhausted")
        next_revision = current + 1
        connection.execute(
            "INSERT INTO product_artifact_curation_inventory"
            "(principal_key,revision) VALUES (?,?) "
            "ON CONFLICT(principal_key) DO UPDATE SET revision=excluded.revision",
            (principal_key, next_revision),
        )
        return next_revision

    @classmethod
    def _write_curation_state(
        cls,
        connection: sqlite3.Connection,
        *,
        principal_key: str,
        state: ArtifactCurationState,
    ) -> None:
        connection.execute(
            "INSERT INTO product_artifact_curations "
            "(principal_key,artifact_id,revision,change_token,active,tags_json,"
            "collections_json,notes,pinned,updated_at_ns) "
            "VALUES (?,?,?,?,?,?,?,?,?,?) "
            "ON CONFLICT(principal_key,artifact_id) DO UPDATE SET "
            "revision=excluded.revision,change_token=excluded.change_token,"
            "active=excluded.active,tags_json=excluded.tags_json,"
            "collections_json=excluded.collections_json,notes=excluded.notes,"
            "pinned=excluded.pinned,updated_at_ns=excluded.updated_at_ns",
            (
                principal_key,
                state.artifact_id,
                state.revision,
                state.change_token,
                int(state.present),
                cls._curation_labels_blob(state.desired.tags),
                cls._curation_labels_blob(state.desired.collections),
                state.desired.notes,
                int(state.desired.pinned),
                state.updated_at_ns,
            ),
        )
        connection.execute(
            "DELETE FROM product_artifact_curation_tags "
            "WHERE principal_key=? AND artifact_id=?",
            (principal_key, state.artifact_id),
        )
        connection.execute(
            "DELETE FROM product_artifact_curation_collections "
            "WHERE principal_key=? AND artifact_id=?",
            (principal_key, state.artifact_id),
        )
        if state.desired.tags:
            connection.executemany(
                "INSERT INTO product_artifact_curation_tags "
                "(principal_key,tag_key,artifact_id,label) VALUES (?,?,?,?)",
                (
                    (
                        principal_key,
                        normalize_artifact_curation_label(label, "tag")[0],
                        state.artifact_id,
                        label,
                    )
                    for label in state.desired.tags
                ),
            )
        if state.desired.collections:
            connection.executemany(
                "INSERT INTO product_artifact_curation_collections "
                "(principal_key,collection_key,artifact_id,label) "
                "VALUES (?,?,?,?)",
                (
                    (
                        principal_key,
                        normalize_artifact_curation_label(label, "collection")[0],
                        state.artifact_id,
                        label,
                    )
                    for label in state.desired.collections
                ),
            )

    @staticmethod
    def _curation_effects(
        *,
        changed_count: int,
        references_created: int,
        references_removed: int,
        applied: bool,
    ) -> dict[str, Any]:
        return {
            "curation_mutated": applied and changed_count > 0,
            "curation_rows_changed": changed_count if applied else 0,
            "retention_references_created": references_created if applied else 0,
            "retention_references_removed": references_removed if applied else 0,
            "immutable_manifest_mutated": False,
            "artifact_inventory_mutated": False,
            "artifact_bytes_written": False,
            "process_started": False,
            "network_used": False,
        }

    def preview_curation_batch(
        self,
        principal_id: str,
        batch: ArtifactCurationBatch,
        *,
        cancel_check: Callable[[], bool] | None = None,
    ) -> Mapping[str, Any]:
        principal_key = self._curation_principal_key(principal_id)
        if not isinstance(batch, ArtifactCurationBatch):
            raise TypeError("batch must be ArtifactCurationBatch")
        self._curation_check_cancel(cancel_check)
        with self._connection() as connection:
            connection.execute("BEGIN")
            try:
                artifact_inventory_revision = (
                    self._artifact_inventory_revision_in_connection(connection)
                )
                curation_revision = self._curation_inventory_revision(
                    connection,
                    principal_key,
                )
                items = []
                for item in batch.items:
                    self._curation_check_cancel(cancel_check)
                    if connection.execute(
                        "SELECT 1 FROM product_artifacts WHERE artifact_id=?",
                        (item.artifact_id,),
                    ).fetchone() is None:
                        raise KeyError("artifact is missing")
                    current = self._validated_current_curation(
                        connection,
                        principal_key,
                        item.artifact_id,
                    )
                    self._assert_expected_curation(
                        current,
                        expected_revision=item.expected_revision,
                        expected_change_token=item.expected_change_token,
                    )
                    would_change = current.desired != item.desired
                    next_revision = current.revision + int(would_change)
                    items.append(
                        {
                            "artifact_id": item.artifact_id,
                            "current": current.as_dict(),
                            "desired": item.desired.as_dict(),
                            "would_change": would_change,
                            "next_revision": next_revision,
                            "next_change_token": artifact_curation_change_token(
                                item.artifact_id,
                                next_revision,
                                item.desired if would_change else current.desired,
                            ),
                        }
                    )
                self._curation_check_cancel(cancel_check)
                connection.execute("COMMIT")
            except BaseException:
                if connection.in_transaction:
                    connection.execute("ROLLBACK")
                raise
        changed_count = sum(int(item["would_change"]) for item in items)
        preview = {
            "schema_version": 1,
            "action": "curation_preview",
            "applied": False,
            "replayed": False,
            "artifact_inventory_revision": artifact_inventory_revision,
            "curation_revision": curation_revision,
            "items": items,
            "effects": self._curation_effects(
                changed_count=changed_count,
                references_created=0,
                references_removed=0,
                applied=False,
            ),
        }
        _curation_json(
            preview,
            maximum=MAX_ARTIFACT_CURATION_RESPONSE_BYTES,
        )
        return MappingProxyType(preview)

    @staticmethod
    def _curation_state_from_public_mapping(
        value: Mapping[str, Any],
    ) -> ArtifactCurationState:
        expected = {
            "schema_version",
            "artifact_id",
            "revision",
            "change_token",
            "present",
            "tags",
            "collections",
            "notes",
            "pinned",
            "updated_at_ns",
        }
        if not isinstance(value, Mapping) or set(value) != expected:
            raise ProductArtifactIntegrityError(
                "stored curation receipt state is malformed"
            )
        if value["schema_version"] != 1 or not isinstance(value["present"], bool):
            raise ProductArtifactIntegrityError(
                "stored curation receipt state version is invalid"
            )
        try:
            desired = ArtifactCurationDesired(
                tags=value["tags"],
                collections=value["collections"],
                notes=value["notes"],
                pinned=value["pinned"],
            )
            state = ArtifactCurationState(
                artifact_id=value["artifact_id"],
                revision=value["revision"],
                change_token=value["change_token"],
                desired=desired,
                updated_at_ns=value["updated_at_ns"],
            )
        except (TypeError, ValueError) as exc:
            raise ProductArtifactIntegrityError(
                "stored curation receipt state is invalid"
            ) from exc
        if state.present != value["present"] or state.as_dict() != dict(value):
            raise ProductArtifactIntegrityError(
                "stored curation receipt state is not canonical"
            )
        return state

    @classmethod
    def _curation_receipt_from_blob(
        cls,
        raw: Any,
        *,
        replayed: bool,
        expected_command_key: str,
    ) -> Mapping[str, Any]:
        if not isinstance(raw, bytes) or len(raw) > 2 * 1024 * 1024:
            raise ProductArtifactIntegrityError(
                "stored artifact curation receipt exceeds its bound"
            )
        try:
            value = json.loads(raw.decode("utf-8"))
        except (UnicodeError, ValueError) as exc:
            raise ProductArtifactIntegrityError(
                "stored artifact curation receipt is unreadable"
            ) from exc
        expected = {
            "schema_version",
            "action",
            "applied",
            "idempotency_key",
            "replayed",
            "artifact_inventory_revision",
            "curation_revision",
            "items",
            "effects",
        }
        if not isinstance(value, dict) or set(value) != expected:
            raise ProductArtifactIntegrityError(
                "stored artifact curation receipt fields are invalid"
            )
        try:
            validate_artifact_curation_idempotency_key(value["idempotency_key"])
        except (TypeError, ValueError) as exc:
            raise ProductArtifactIntegrityError(
                "stored artifact curation receipt identity is invalid"
            ) from exc
        if cls._curation_command_key(value["idempotency_key"]) != expected_command_key:
            raise ProductArtifactIntegrityError(
                "stored artifact curation receipt command identity differs"
            )
        if (
            value["schema_version"] != 1
            or value["action"] != "curation_apply"
            or value["applied"] is not True
            or value["replayed"] is not False
            or isinstance(value["artifact_inventory_revision"], bool)
            or not isinstance(value["artifact_inventory_revision"], int)
            or value["artifact_inventory_revision"] < 1
            or isinstance(value["curation_revision"], bool)
            or not isinstance(value["curation_revision"], int)
            or value["curation_revision"] < 0
            or not isinstance(value["items"], list)
            or not 1 <= len(value["items"]) <= 64
        ):
            raise ProductArtifactIntegrityError(
                "stored artifact curation receipt values are invalid"
            )
        item_fields = {
            "artifact_id",
            "prior_revision",
            "state",
            "changed",
            "pin_reference_created",
            "pin_reference_removed",
        }
        identities: list[str] = []
        changed_count = 0
        references_created = 0
        references_removed = 0
        for item in value["items"]:
            if not isinstance(item, dict) or set(item) != item_fields:
                raise ProductArtifactIntegrityError(
                    "stored artifact curation receipt item is malformed"
                )
            state = cls._curation_state_from_public_mapping(item["state"])
            if item["artifact_id"] != state.artifact_id:
                raise ProductArtifactIntegrityError(
                    "stored artifact curation receipt identities disagree"
                )
            prior_revision = item["prior_revision"]
            if (
                isinstance(prior_revision, bool)
                or not isinstance(prior_revision, int)
                or prior_revision < 0
                or not isinstance(item["changed"], bool)
                or not isinstance(item["pin_reference_created"], bool)
                or not isinstance(item["pin_reference_removed"], bool)
                or (
                    item["pin_reference_created"]
                    and item["pin_reference_removed"]
                )
                or state.revision != prior_revision + int(item["changed"])
            ):
                raise ProductArtifactIntegrityError(
                    "stored artifact curation receipt transition is invalid"
                )
            identities.append(state.artifact_id)
            changed_count += int(item["changed"])
            references_created += int(item["pin_reference_created"])
            references_removed += int(item["pin_reference_removed"])
        if identities != sorted(set(identities)):
            raise ProductArtifactIntegrityError(
                "stored artifact curation receipt items are not canonical"
            )
        expected_effects = cls._curation_effects(
            changed_count=changed_count,
            references_created=references_created,
            references_removed=references_removed,
            applied=True,
        )
        if value["effects"] != expected_effects or _curation_json(value) != raw:
            raise ProductArtifactIntegrityError(
                "stored artifact curation receipt is inconsistent"
            )
        value["replayed"] = replayed
        return MappingProxyType(value)

    @staticmethod
    def _compact_curation_commands(
        connection: sqlite3.Connection,
        *,
        principal_key: str,
        current_command_key: str,
    ) -> None:
        connection.execute(
            "UPDATE product_artifact_curation_commands SET receipt_json=? "
            "WHERE principal_key=? AND command_id<>? AND receipt_json<>? "
            "AND command_id NOT IN ("
            "SELECT command_id FROM product_artifact_curation_commands "
            "WHERE principal_key=? AND command_id<>? AND receipt_json<>? "
            "ORDER BY created_at_ns DESC,command_id DESC LIMIT ?)",
            (
                _EXPIRED_CURATION_RECEIPT,
                principal_key,
                current_command_key,
                _EXPIRED_CURATION_RECEIPT,
                principal_key,
                current_command_key,
                _EXPIRED_CURATION_RECEIPT,
                MAX_ARTIFACT_CURATION_REPLAY_RECEIPTS - 1,
            ),
        )

    def apply_curation_batch(
        self,
        principal_id: str,
        batch: ArtifactCurationBatch,
        *,
        idempotency_key: str,
        cancel_check: Callable[[], bool] | None = None,
        changed_at_ns: int | None = None,
    ) -> Mapping[str, Any]:
        principal_key = self._curation_principal_key(principal_id)
        if not isinstance(batch, ArtifactCurationBatch):
            raise TypeError("batch must be ArtifactCurationBatch")
        command_id = validate_artifact_curation_idempotency_key(idempotency_key)
        command_key = self._curation_command_key(command_id)
        request_sha256 = batch.request_sha256(action="curation_apply")
        observed_at = (
            time.time_ns()
            if changed_at_ns is None
            else _positive(changed_at_ns, "changed_at_ns")
        )
        self._curation_check_cancel(cancel_check)
        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                command = connection.execute(
                    "SELECT request_sha256,receipt_json "
                    "FROM product_artifact_curation_commands "
                    "WHERE principal_key=? AND command_id=?",
                    (principal_key, command_key),
                ).fetchone()
                if command is not None:
                    if command["request_sha256"] != request_sha256:
                        raise ProductArtifactConflict(
                            "artifact curation idempotency key was reused"
                        )
                    if command["receipt_json"] == _EXPIRED_CURATION_RECEIPT:
                        raise ProductArtifactConflict(
                            "artifact curation replay receipt has expired"
                        )
                    receipt = self._curation_receipt_from_blob(
                        command["receipt_json"],
                        replayed=True,
                        expected_command_key=command_key,
                    )
                    connection.execute("COMMIT")
                    return receipt
                artifact_inventory_revision = (
                    self._artifact_inventory_revision_in_connection(connection)
                )
                current_states: list[ArtifactCurationState] = []
                for item in batch.items:
                    self._curation_check_cancel(cancel_check)
                    if connection.execute(
                        "SELECT 1 FROM product_artifacts WHERE artifact_id=?",
                        (item.artifact_id,),
                    ).fetchone() is None:
                        raise KeyError("artifact is missing")
                    current = self._validated_current_curation(
                        connection,
                        principal_key,
                        item.artifact_id,
                    )
                    self._assert_expected_curation(
                        current,
                        expected_revision=item.expected_revision,
                        expected_change_token=item.expected_change_token,
                    )
                    current_states.append(current)
                self._curation_check_cancel(cancel_check)
                results = []
                references_created = 0
                references_removed = 0
                changed_count = 0
                for item, current in zip(batch.items, current_states, strict=True):
                    self._curation_check_cancel(cancel_check)
                    changed = current.desired != item.desired
                    pin_created = False
                    pin_removed = False
                    if changed:
                        if current.revision >= _MAX_SQLITE_INTEGER:
                            raise ProductArtifactError(
                                "artifact curation revision is exhausted"
                            )
                        state = ArtifactCurationState(
                            artifact_id=item.artifact_id,
                            revision=current.revision + 1,
                            change_token=artifact_curation_change_token(
                                item.artifact_id,
                                current.revision + 1,
                                item.desired,
                            ),
                            desired=item.desired,
                            updated_at_ns=observed_at,
                        )
                        pin_created, pin_removed = self._transition_curation_pin(
                            connection,
                            principal_key=principal_key,
                            artifact_id=item.artifact_id,
                            was_pinned=current.desired.pinned,
                            pinned=item.desired.pinned,
                            changed_at_ns=observed_at,
                        )
                        self._write_curation_state(
                            connection,
                            principal_key=principal_key,
                            state=state,
                        )
                        changed_count += 1
                        references_created += int(pin_created)
                        references_removed += int(pin_removed)
                    else:
                        state = current
                    results.append(
                        {
                            "artifact_id": item.artifact_id,
                            "prior_revision": current.revision,
                            "state": state.as_dict(),
                            "changed": changed,
                            "pin_reference_created": pin_created,
                            "pin_reference_removed": pin_removed,
                        }
                    )
                curation_revision = (
                    self._next_curation_inventory_revision(
                        connection,
                        principal_key,
                    )
                    if changed_count
                    else self._curation_inventory_revision(
                        connection,
                        principal_key,
                    )
                )
                receipt_value = {
                    "schema_version": 1,
                    "action": "curation_apply",
                    "applied": True,
                    "idempotency_key": command_id,
                    "replayed": False,
                    "artifact_inventory_revision": artifact_inventory_revision,
                    "curation_revision": curation_revision,
                    "items": results,
                    "effects": self._curation_effects(
                        changed_count=changed_count,
                        references_created=references_created,
                        references_removed=references_removed,
                        applied=True,
                    ),
                }
                receipt_raw = _curation_json(receipt_value)
                connection.execute(
                    "INSERT INTO product_artifact_curation_commands "
                    "(principal_key,command_id,request_sha256,receipt_json,created_at_ns) "
                    "VALUES (?,?,?,?,?)",
                    (
                        principal_key,
                        command_key,
                        request_sha256,
                        receipt_raw,
                        observed_at,
                    ),
                )
                self._compact_curation_commands(
                    connection,
                    principal_key=principal_key,
                    current_command_key=command_key,
                )
                receipt = self._curation_receipt_from_blob(
                    receipt_raw,
                    replayed=False,
                    expected_command_key=command_key,
                )
                connection.execute("COMMIT")
            except BaseException:
                if connection.in_transaction:
                    connection.execute("ROLLBACK")
                raise
        return receipt

    @staticmethod
    def _expected_snapshot_revision(
        value: int | None,
        field: str,
        *,
        minimum: int,
    ) -> int | None:
        if value is None:
            return None
        if isinstance(value, bool) or not isinstance(value, int) or value < minimum:
            raise ValueError(f"{field} is invalid")
        return value

    @classmethod
    def _assert_curation_snapshot_revisions(
        cls,
        connection: sqlite3.Connection,
        *,
        principal_key: str,
        expected_artifact_inventory_revision: int | None,
        expected_curation_revision: int | None,
    ) -> tuple[int, int]:
        artifact_revision = cls._artifact_inventory_revision_in_connection(connection)
        curation_revision = cls._curation_inventory_revision(
            connection,
            principal_key,
        )
        if (
            expected_artifact_inventory_revision is not None
            and artifact_revision != expected_artifact_inventory_revision
        ) or (
            expected_curation_revision is not None
            and curation_revision != expected_curation_revision
        ):
            raise ProductArtifactConflict(
                "artifact curation collection revision is stale"
            )
        return artifact_revision, curation_revision

    def enumerate_curation_page(
        self,
        principal_id: str,
        *,
        after_artifact_id: str | None = None,
        limit: int = MAX_ARTIFACT_CURATION_PAGE,
        tag: str | None = None,
        collection: str | None = None,
        pinned: bool | None = None,
        expected_artifact_inventory_revision: int | None = None,
        expected_curation_revision: int | None = None,
        cancel_check: Callable[[], bool] | None = None,
    ) -> ProductArtifactCurationPage:
        """Return one caller-only, indexed curation page from one DB snapshot."""

        principal_key = self._curation_principal_key(principal_id)
        cursor = None if after_artifact_id is None else _artifact_id(after_artifact_id)
        if (
            isinstance(limit, bool)
            or not isinstance(limit, int)
            or not 1 <= limit <= MAX_ARTIFACT_CURATION_PAGE
        ):
            raise ValueError("artifact curation page limit is invalid")
        if pinned is not None and not isinstance(pinned, bool):
            raise TypeError("pinned filter must be boolean or null")
        tag_key = (
            None
            if tag is None
            else normalize_artifact_curation_label(tag, "tag")[0]
        )
        collection_key = (
            None
            if collection is None
            else normalize_artifact_curation_label(collection, "collection")[0]
        )
        expected_artifact_revision = self._expected_snapshot_revision(
            expected_artifact_inventory_revision,
            "expected_artifact_inventory_revision",
            minimum=1,
        )
        expected_overlay_revision = self._expected_snapshot_revision(
            expected_curation_revision,
            "expected_curation_revision",
            minimum=0,
        )
        predicates = ["c.principal_key=?", "c.active=1"]
        parameters: list[str | int] = [principal_key]
        if cursor is not None:
            predicates.append("c.artifact_id COLLATE BINARY > ?")
            parameters.append(cursor)
        if pinned is not None:
            predicates.append("c.pinned=?")
            parameters.append(int(pinned))
        if tag_key is not None:
            predicates.append(
                "EXISTS (SELECT 1 FROM product_artifact_curation_tags AS t "
                "WHERE t.principal_key=c.principal_key "
                "AND t.artifact_id=c.artifact_id AND t.tag_key=?)"
            )
            parameters.append(tag_key)
        if collection_key is not None:
            predicates.append(
                "EXISTS (SELECT 1 FROM product_artifact_curation_collections AS x "
                "WHERE x.principal_key=c.principal_key "
                "AND x.artifact_id=c.artifact_id AND x.collection_key=?)"
            )
            parameters.append(collection_key)
        parameters.append(limit + 1)
        self._curation_check_cancel(cancel_check)
        with self._connection() as connection:
            connection.execute("BEGIN")
            try:
                artifact_revision, curation_revision = (
                    self._assert_curation_snapshot_revisions(
                        connection,
                        principal_key=principal_key,
                        expected_artifact_inventory_revision=(
                            expected_artifact_revision
                        ),
                        expected_curation_revision=expected_overlay_revision,
                    )
                )
                rows = connection.execute(
                    "SELECT a.* FROM product_artifact_curations AS c "
                    "JOIN product_artifacts AS a ON a.artifact_id=c.artifact_id "
                    "WHERE "
                    + " AND ".join(predicates)
                    + " ORDER BY c.artifact_id COLLATE BINARY ASC LIMIT ?",
                    tuple(parameters),
                ).fetchall()
                validated: list[ProductArtifactCurationEntry] = []
                for row in rows:
                    self._curation_check_cancel(cancel_check)
                    manifest = self._manifest_from_row(row)
                    state = self._validated_current_curation(
                        connection,
                        principal_key,
                        manifest.artifact_id,
                    )
                    if not state.present:
                        raise ProductArtifactIntegrityError(
                            "active artifact curation page row is empty"
                        )
                    validated.append(ProductArtifactCurationEntry(manifest, state))
                connection.execute("COMMIT")
            except BaseException:
                if connection.in_transaction:
                    connection.execute("ROLLBACK")
                raise
        has_more = len(validated) > limit
        entries = tuple(validated[:limit])
        return ProductArtifactCurationPage(
            artifact_inventory_revision=artifact_revision,
            curation_revision=curation_revision,
            entries=entries,
            next_after_artifact_id=(
                entries[-1].manifest.artifact_id if has_more and entries else None
            ),
            has_more=has_more,
        )

    def enumerate_curation_collection_counts(
        self,
        principal_id: str,
        *,
        after_collection: str | None = None,
        limit: int = MAX_ARTIFACT_CURATION_PAGE,
        expected_artifact_inventory_revision: int | None = None,
        expected_curation_revision: int | None = None,
        cancel_check: Callable[[], bool] | None = None,
    ) -> ProductArtifactCurationCollectionPage:
        """Return bounded caller-only collection counts using indexed keys."""

        principal_key = self._curation_principal_key(principal_id)
        cursor_key = (
            None
            if after_collection is None
            else normalize_artifact_curation_label(
                after_collection,
                "after_collection",
            )[0]
        )
        if (
            isinstance(limit, bool)
            or not isinstance(limit, int)
            or not 1 <= limit <= MAX_ARTIFACT_CURATION_PAGE
        ):
            raise ValueError("artifact curation collection limit is invalid")
        expected_artifact_revision = self._expected_snapshot_revision(
            expected_artifact_inventory_revision,
            "expected_artifact_inventory_revision",
            minimum=1,
        )
        expected_overlay_revision = self._expected_snapshot_revision(
            expected_curation_revision,
            "expected_curation_revision",
            minimum=0,
        )
        where = "x.principal_key=? AND c.active=1"
        parameters: list[str | int] = [principal_key]
        if cursor_key is not None:
            where += " AND x.collection_key COLLATE BINARY > ?"
            parameters.append(cursor_key)
        parameters.append(limit + 1)
        self._curation_check_cancel(cancel_check)
        with self._connection() as connection:
            connection.execute("BEGIN")
            try:
                artifact_revision, curation_revision = (
                    self._assert_curation_snapshot_revisions(
                        connection,
                        principal_key=principal_key,
                        expected_artifact_inventory_revision=(
                            expected_artifact_revision
                        ),
                        expected_curation_revision=expected_overlay_revision,
                    )
                )
                rows = connection.execute(
                    "SELECT x.collection_key,MIN(x.label) AS label,COUNT(*) AS n "
                    "FROM product_artifact_curation_collections AS x "
                    "JOIN product_artifact_curations AS c "
                    "ON c.principal_key=x.principal_key "
                    "AND c.artifact_id=x.artifact_id "
                    "JOIN product_artifacts AS a ON a.artifact_id=x.artifact_id "
                    "WHERE "
                    + where
                    + " GROUP BY x.collection_key "
                    "ORDER BY x.collection_key COLLATE BINARY ASC LIMIT ?",
                    tuple(parameters),
                ).fetchall()
                counts: list[ProductArtifactCurationCollectionCount] = []
                for row in rows:
                    self._curation_check_cancel(cancel_check)
                    label = row["label"]
                    count = row["n"]
                    if (
                        not isinstance(label, str)
                        or isinstance(count, bool)
                        or not isinstance(count, int)
                        or count < 1
                        or normalize_artifact_curation_label(
                            label,
                            "collection",
                        )[0]
                        != row["collection_key"]
                    ):
                        raise ProductArtifactIntegrityError(
                            "stored artifact collection index is invalid"
                        )
                    counts.append(ProductArtifactCurationCollectionCount(label, count))
                connection.execute("COMMIT")
            except BaseException:
                if connection.in_transaction:
                    connection.execute("ROLLBACK")
                raise
        has_more = len(counts) > limit
        values = tuple(counts[:limit])
        return ProductArtifactCurationCollectionPage(
            artifact_inventory_revision=artifact_revision,
            curation_revision=curation_revision,
            collections=values,
            next_after_collection=(
                values[-1].collection if has_more and values else None
            ),
            has_more=has_more,
        )

    def enumerate_media_page(
        self,
        principal_id: str,
        *,
        query: str = "",
        family: str = "all",
        source: str = "", subdir: str = "", prefix: str = "", prompt_id: str = "",
        since: float | None = None, sort: str = "newest",
        after_artifact_id: str | None = None,
        limit: int = MAX_ARTIFACT_DIRECTORY_PAGE,
        tag: str | None = None,
        collection: str | None = None,
        pinned: bool | None = None,
        expected_artifact_inventory_revision: int | None = None,
        expected_curation_revision: int | None = None,
        cancel_check: Callable[[], bool] | None = None,
    ) -> tuple[ProductArtifactDirectoryPage, int]:
        """Filter the complete metadata collection before bounded keyset paging.

        Creation time and artifact identity form an indexed newest-first keyset.
        Organization predicates use only this caller's indexed overlay. SQLite's
        progress callback interrupts sparse scans when the request ends.
        """
        principal_key = self._curation_principal_key(principal_id)
        cursor = None if after_artifact_id is None else _artifact_id(after_artifact_id)
        if (not isinstance(query, str) or len(query.encode("utf-8")) > 512
                or any(ord(character) < 32 or ord(character) == 127 for character in query)):
            raise ValueError("media query must be control-free text within 512 UTF-8 bytes")
        if not isinstance(family, str) or family not in {
            "all", "audio", "video", "image", "text", "data", "other"
        }:
            raise ValueError("media family is invalid")
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= MAX_ARTIFACT_DIRECTORY_PAGE:
            raise ValueError("media page limit is invalid")
        if pinned is not None and not isinstance(pinned, bool):
            raise TypeError("pinned filter must be boolean or null")
        if cancel_check is not None and not callable(cancel_check):
            raise TypeError("cancel_check must be callable or null")
        expected_artifact_revision = self._expected_snapshot_revision(
            expected_artifact_inventory_revision, "expected_artifact_inventory_revision", minimum=1)
        expected_overlay_revision = self._expected_snapshot_revision(
            expected_curation_revision, "expected_curation_revision", minimum=0)
        predicates, parameters, order_expression, direction = media_sql_filters(
            source=source, subdir=subdir, prefix=prefix, prompt_id=prompt_id, since=since, sort=sort)
        media_type = "lower(json_extract(CAST(a.manifest_json AS TEXT), '$.media_type'))"
        if family != "all":
            prefix = f"substr({media_type}, 1, instr({media_type}, '/') - 1)"
            if family == "other":
                predicates.append(f"{prefix} NOT IN ('audio','video','image','text','application')")
            else:
                predicates.append(f"{prefix} = ?")
                parameters.append("application" if family == "data" else family)
        needle = query.strip().lower()
        if needle:
            fields = ["a.artifact_id", media_type, NAME_SQL] + [
                f"json_extract(CAST(a.manifest_json AS TEXT), '$.{field}')"
                for field in ("producer", "operation_id", "job_id")
            ]
            predicates.append("(" + " OR ".join(
                f"instr(ar_unicode_lower(coalesce({field}, '')), ?) > 0" for field in fields) + ")")
            parameters.extend([needle] * len(fields))
        if tag is not None or collection is not None or pinned is not None:
            organization = ["c.principal_key=?", "c.artifact_id=a.artifact_id", "c.active=1"]
            parameters.append(principal_key)
            if pinned is not None:
                organization.append("c.pinned=?")
                parameters.append(int(pinned))
            for value, table, column in (
                (tag, "product_artifact_curation_tags", "tag_key"),
                (collection, "product_artifact_curation_collections", "collection_key"),
            ):
                if value is not None:
                    organization.append(
                        f"EXISTS (SELECT 1 FROM {table} AS x WHERE x.principal_key=c.principal_key "
                        f"AND x.artifact_id=c.artifact_id AND x.{column}=?)")
                    parameters.append(normalize_artifact_curation_label(value, column)[0])
            predicates.append("EXISTS (SELECT 1 FROM product_artifact_curations AS c WHERE "
                              + " AND ".join(organization) + ")")
        self._curation_check_cancel(cancel_check)
        interrupted = False

        def check_progress() -> int:
            nonlocal interrupted
            interrupted = bool(cancel_check and cancel_check())
            return int(interrupted)

        with self._connection() as connection:
            connection.execute("BEGIN")
            try:
                artifact_revision, curation_revision = self._assert_curation_snapshot_revisions(
                    connection, principal_key=principal_key,
                    expected_artifact_inventory_revision=expected_artifact_revision,
                    expected_curation_revision=expected_overlay_revision)
                media_predicates = list(predicates)
                media_parameters = list(parameters)
                if cursor is not None:
                    cursor_row = connection.execute(
                        f"SELECT {order_expression} AS sort_value FROM product_artifacts AS a WHERE artifact_id=?",
                        (cursor,),
                    ).fetchone()
                    if cursor_row is None:
                        raise ProductArtifactConflict(
                            "Media page cursor is no longer available; refresh from the first page"
                        )
                    cursor_value = cursor_row["sort_value"]
                    comparison = ">" if direction == "ASC" else "<"
                    media_predicates.append(
                        f"({order_expression} COLLATE BINARY, a.artifact_id COLLATE BINARY) {comparison} (?, ?)"
                    )
                    media_parameters.extend((cursor_value, cursor))
                statement = "SELECT a.* FROM product_artifacts AS a"
                if media_predicates:
                    statement += " WHERE " + " AND ".join(media_predicates)
                statement += (
                    f" ORDER BY {order_expression} COLLATE BINARY {direction}, "
                    f"a.artifact_id COLLATE BINARY {direction} LIMIT ?"
                )
                media_parameters.append(limit)
                connection.set_progress_handler(check_progress, 1000)
                rows = connection.execute(statement, media_parameters).fetchall()
                manifests = []
                for row in rows:
                    self._curation_check_cancel(cancel_check)
                    manifests.append(self._manifest_from_row(row))
                connection.set_progress_handler(None, 0)
                connection.execute("COMMIT")
            except BaseException as error:
                connection.set_progress_handler(None, 0)
                if connection.in_transaction:
                    connection.execute("ROLLBACK")
                if interrupted and isinstance(error, sqlite3.OperationalError):
                    raise ProductArtifactCancellationError("media search was cancelled") from error
                raise
        return ProductArtifactDirectoryPage(
            artifact_revision, tuple(manifests), order=sort
        ), curation_revision

    @contextmanager
    def retention_scan(
        self, *, cancel_check: Callable[[], bool] | None = None, category: str = "all", include_names: bool = False
    ) -> Iterator[tuple[int, int, int, Iterator[dict[str, Any]]]]:
        """Library media and export bundles oldest first with deletability facts.

        Read-only. ``referenced`` covers every retention reference, including
        curation pins, but not the import mark (mark_imported), which delete()
        does not treat as a hold either; ``lineage_parent`` artifacts are retained by derived
        media. Yields revision, count, byte total and streamed rows from one read
        transaction; callers need not retain the complete library in memory.
        """
        if cancel_check is not None and not callable(cancel_check):
            raise TypeError("cancel_check must be callable or null")
        if not isinstance(include_names,bool):
            raise TypeError("include_names must be boolean")
        media_type = "lower(json_extract(CAST(a.manifest_json AS TEXT), '$.media_type'))"
        if not isinstance(category, str) or category not in {'all', 'image', 'audio', 'video', 'browser', 'exports'}:
            raise ValueError('Unknown media storage category')
        family = f"substr({media_type}, 1, instr({media_type}, '/') - 1)"
        producer = "json_extract(CAST(a.manifest_json AS TEXT), '$.producer')"
        category_sql = f"CASE WHEN {producer}='artifacts.export_bundle' THEN 'exports' WHEN {producer}='browser.control' THEN 'browser' ELSE {family} END"
        source = (f"FROM product_artifacts AS a WHERE ({family} IN ('image','audio','video') "
                  "OR json_extract(CAST(a.manifest_json AS TEXT), '$.producer')='artifacts.export_bundle') ")
        parameters = () if category == 'all' else (category,)
        if category != 'all':
            source += f"AND ({category_sql})=? "
        display_name = NAME_SQL if include_names else "NULL"
        interrupted = False

        def check_progress() -> int:
            nonlocal interrupted
            interrupted = bool(cancel_check and cancel_check())
            return int(interrupted)

        with self._connection() as connection:
            connection.execute("BEGIN")
            try:
                revision_row = connection.execute(
                    "SELECT revision FROM product_artifact_inventory WHERE singleton=1"
                ).fetchone()
                if revision_row is None:
                    raise ProductArtifactIntegrityError("artifact inventory revision is missing")
                connection.set_progress_handler(check_progress, 1000)
                totals = connection.execute(
                    "SELECT COUNT(*) AS count, COALESCE(SUM(a.size_bytes),0) AS bytes " + source, parameters
                ).fetchone()
                rows = connection.execute(
                    f"SELECT a.artifact_id, a.size_bytes, a.created_at_ns, {media_type} AS media_type, {category_sql} AS category, {display_name} AS display_name, "
                    "EXISTS(SELECT 1 FROM product_artifact_references AS r "  # The import mark is not a hold (delete).
                    "WHERE r.artifact_id=a.artifact_id AND NOT (r.owner_kind='system' AND r.owner_id='"
                    + IMPORT_MARK_OWNER + "')) AS referenced, "
                    "EXISTS(SELECT 1 FROM product_artifact_lineage AS l "
                    "WHERE l.parent_artifact_id=a.artifact_id) AS lineage_parent "
                    + source + "ORDER BY a.created_at_ns, a.artifact_id COLLATE BINARY", parameters
                )
                yield int(revision_row["revision"]), int(totals["count"]), int(totals["bytes"]), (
                    {"artifact_id": row["artifact_id"], "size_bytes": int(row["size_bytes"]),
                     "created_at_ns": int(row["created_at_ns"]), "media_type": row["media_type"], "display_name": row["display_name"],
                     "referenced": bool(row["referenced"]), "lineage_parent": bool(row["lineage_parent"]), "category": row["category"]}
                    for row in rows
                )
                rows.close()
                connection.set_progress_handler(None, 0)
                connection.execute("COMMIT")
            except BaseException as error:
                connection.set_progress_handler(None, 0)
                if connection.in_transaction:
                    connection.execute("ROLLBACK")
                if interrupted and isinstance(error, sqlite3.OperationalError):
                    raise ProductArtifactCancellationError("retention scan was cancelled") from error
                raise

    def enumerate_manifests(
        self,
        *,
        after_artifact_id: str | None = None,
        limit: int = MAX_ARTIFACT_DIRECTORY_PAGE,
    ) -> tuple[ProductArtifactManifest, ...]:
        """Return one integrity-validated keyset page of current manifests."""

        return self.enumerate_manifest_page(
            after_artifact_id=after_artifact_id,
            limit=limit,
        ).manifests

    def enumerate_manifest_page(
        self,
        *,
        after_artifact_id: str | None = None,
        limit: int = MAX_ARTIFACT_DIRECTORY_PAGE,
    ) -> ProductArtifactDirectoryPage:
        """Read a revision and keyset page from one SQLite snapshot."""

        cursor = None if after_artifact_id is None else _artifact_id(after_artifact_id)
        if (
            isinstance(limit, bool)
            or not isinstance(limit, int)
            or not 1 <= limit <= MAX_ARTIFACT_DIRECTORY_PAGE
        ):
            raise ValueError("artifact enumeration limit is invalid")
        where = "" if cursor is None else " WHERE artifact_id COLLATE BINARY > ?"
        parameters: tuple[str | int, ...] = (
            (limit,) if cursor is None else (cursor, limit)
        )
        with self._connection() as connection:
            connection.execute("BEGIN")
            try:
                inventory_rows = connection.execute(
                    "SELECT revision,typeof(revision) AS revision_type "
                    "FROM product_artifact_inventory WHERE singleton=1 LIMIT 2"
                ).fetchall()
                if (
                    len(inventory_rows) != 1
                    or inventory_rows[0]["revision_type"] != "integer"
                    or not isinstance(inventory_rows[0]["revision"], int)
                    or isinstance(inventory_rows[0]["revision"], bool)
                    or inventory_rows[0]["revision"] < 1
                ):
                    raise ProductArtifactIntegrityError(
                        "artifact inventory state is invalid"
                    )
                rows = connection.execute(
                    "SELECT * FROM product_artifacts"
                    + where
                    + " ORDER BY artifact_id COLLATE BINARY ASC LIMIT ?",
                    parameters,
                ).fetchall()
                manifests = tuple(self._manifest_from_row(row) for row in rows)
                revision = inventory_rows[0]["revision"]
                connection.execute("COMMIT")
            except BaseException:
                if connection.in_transaction:
                    connection.execute("ROLLBACK")
                raise
        return ProductArtifactDirectoryPage(
            revision=revision,
            manifests=manifests,
        )

    def verify(
        self,
        artifact_id: str,
        *,
        cancel_check: Callable[[], bool] | None = None,
    ) -> ProductArtifactManifest:
        if cancel_check is not None and not callable(cancel_check):
            raise TypeError("cancel_check must be callable or null")
        manifest = self.require(artifact_id)
        target = self.root / manifest.relative_path
        try:
            before = target.lstat()
        except FileNotFoundError as exc:
            raise ProductArtifactIntegrityError("artifact blob is missing") from exc
        if stat.S_ISLNK(before.st_mode) or not stat.S_ISREG(before.st_mode):
            raise ProductArtifactIntegrityError("artifact blob is not a regular file")
        if before.st_size != manifest.size_bytes:
            raise ProductArtifactIntegrityError("artifact blob size mismatch")
        before_identity = self._blob_stat_identity(before)
        if cancel_check is not None and cancel_check():
            raise ProductArtifactCancellationError(
                "artifact verification was cancelled"
            )
        # Unlike verify_shared_file(), this caches AR's own immutable CAS blobs for repeated Range streaming.
        if self._cached_blob_is_verified(manifest, before_identity):
            return manifest
        observed_sha256 = (
            self._hash_file(target)
            if cancel_check is None
            else self._hash_file(target, cancel_check=cancel_check)
        )
        try:
            after = target.lstat()
        except FileNotFoundError as exc:
            raise ProductArtifactIntegrityError(
                "artifact blob changed during verification"
            ) from exc
        if (
            stat.S_ISLNK(after.st_mode)
            or not stat.S_ISREG(after.st_mode)
            or self._blob_stat_identity(after) != before_identity
        ):
            raise ProductArtifactIntegrityError(
                "artifact blob changed during verification"
            )
        if observed_sha256 != manifest.sha256:
            raise ProductArtifactIntegrityError("artifact blob hash mismatch")
        self._remember_verified_blob(manifest, before_identity)
        return manifest

    def verify_shared_file(
        self,
        artifact_id: str,
        path: Path,
        *,
        cancel_check: Callable[[], bool] | None = None,
    ) -> ProductArtifactManifest | None:
        """Verify an immutable hardlink using the existing exact-stat cache.

        Separate copies return None and require their own content verification.
        A cache miss hashes the canonical CAS blob once, only when its full
        filesystem identity matches the supplied file. No path is published or
        added to the CAS, and a changed inode never inherits another's proof.
        """
        if cancel_check is not None and not callable(cancel_check):
            raise TypeError("cancel_check must be callable or null")
        # Windows ctime can represent creation time rather than change time.
        # Keep independent full tree reads on that platform.
        if os.name != "posix":
            return None
        if cancel_check is not None and cancel_check():
            raise ProductArtifactCancellationError("artifact verification was cancelled")
        manifest = self.require(artifact_id)
        before = path.lstat()
        if not stat.S_ISREG(before.st_mode) or before.st_size != manifest.size_bytes:
            return None
        identity = self._blob_stat_identity(before)
        if not self._cached_blob_is_verified(manifest, identity):
            canonical = (self.root / manifest.relative_path).lstat()
            if not stat.S_ISREG(canonical.st_mode) or self._blob_stat_identity(canonical) != identity:
                return None
            self.verify(artifact_id, cancel_check=cancel_check)
        after = path.lstat()
        if not stat.S_ISREG(after.st_mode) or self._blob_stat_identity(after) != identity:
            raise ProductArtifactIntegrityError("shared artifact changed during verification")
        if cancel_check is not None and cancel_check():
            raise ProductArtifactCancellationError("artifact verification was cancelled")
        # Concurrent LRU eviction is a safe miss, never permission to skip a read.
        return manifest if self._cached_blob_is_verified(manifest, identity) else None

    def resolve_verified_path(
        self,
        artifact_id: str,
        *,
        cancel_check: Callable[[], bool] | None = None,
    ) -> tuple[ProductArtifactManifest, Path]:
        """Return the canonical internal blob path after full verification.

        This is an internal composition boundary for native consumers such as
        llama.cpp.  Public application services continue to expose artifact
        identities and streams, never host filesystem paths.
        """

        manifest = self.verify(artifact_id, cancel_check=cancel_check)
        root = self.root.resolve(strict=True)
        target = (self.root / manifest.relative_path).resolve(strict=True)
        if (
            not target.is_relative_to(root)
            or target.is_symlink()
            or not target.is_file()
        ):
            raise ProductArtifactIntegrityError(
                "verified artifact path escaped the product store"
            )
        return manifest, target

    def iter_range(
        self,
        artifact_id: str,
        *,
        start: int = 0,
        end_exclusive: int | None = None,
        chunk_bytes: int = ARTIFACT_TRANSFER_CHUNK_BYTES,
        cancel_check: Callable[[], bool] | None = None,
    ) -> Iterator[bytes]:
        manifest = self.verify(artifact_id, cancel_check=cancel_check)
        yield from self.iter_verified_range(
            manifest,
            start=start,
            end_exclusive=end_exclusive,
            chunk_bytes=chunk_bytes,
            cancel_check=cancel_check,
        )

    def iter_verified_range(
        self,
        manifest: ProductArtifactManifest,
        *,
        start: int = 0,
        end_exclusive: int | None = None,
        chunk_bytes: int = ARTIFACT_TRANSFER_CHUNK_BYTES,
        cancel_check: Callable[[], bool] | None = None,
    ) -> Iterator[bytes]:
        """Stream a range after one explicit ``verify`` without hashing twice."""

        if not isinstance(manifest, ProductArtifactManifest):
            raise TypeError("manifest must be a ProductArtifactManifest")
        if self.require(manifest.artifact_id) != manifest:
            raise ProductArtifactIntegrityError(
                "verified artifact manifest no longer matches the store"
            )
        if isinstance(start, bool) or not isinstance(start, int) or start < 0:
            raise ValueError("range start must be a nonnegative integer")
        end = manifest.size_bytes if end_exclusive is None else end_exclusive
        if isinstance(end, bool) or not isinstance(end, int):
            raise TypeError("range end must be an integer or null")
        if start >= manifest.size_bytes or not start < end <= manifest.size_bytes:
            raise ValueError("artifact byte range is unsatisfiable")
        if (
            isinstance(chunk_bytes, bool)
            or not isinstance(chunk_bytes, int)
            or not 1 <= chunk_bytes <= 8 * 1024 * 1024
        ):
            raise ValueError("chunk_bytes must be between 1 and 8 MiB")
        if cancel_check is not None and not callable(cancel_check):
            raise TypeError("cancel_check must be callable or null")
        remaining = end - start
        target = self.root / manifest.relative_path
        try:
            mode = target.lstat().st_mode
        except FileNotFoundError as exc:
            raise ProductArtifactIntegrityError("artifact blob is missing") from exc
        if stat.S_ISLNK(mode) or not stat.S_ISREG(mode):
            raise ProductArtifactIntegrityError("artifact blob is not a regular file")
        if target.stat().st_size != manifest.size_bytes:
            raise ProductArtifactIntegrityError("artifact blob size mismatch")
        with target.open("rb") as stream:
            stream.seek(start)
            while remaining:
                if cancel_check is not None and cancel_check():
                    raise ProductArtifactCancellationError(
                        "artifact range delivery was cancelled"
                    )
                chunk = stream.read(min(chunk_bytes, remaining))
                if not chunk:
                    raise ProductArtifactIntegrityError(
                        "artifact ended during range delivery"
                    )
                remaining -= len(chunk)
                yield chunk

    def ensure_reference(
        self, reference: ProductArtifactReference
    ) -> tuple[ProductArtifactReference, bool]:
        """Ensure an immutable reference exists and report whether it was created."""
        if not isinstance(reference, ProductArtifactReference):
            raise TypeError("reference must be a ProductArtifactReference")
        if (
            reference.owner_kind == "curation"
            or reference.reference_id.startswith("curation-pin:")
            or reference.owner_id.startswith("curation-owner:")
        ):
            raise ValueError(
                "curation reference identities are reserved to the curation authority"
            )
        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                if (
                    connection.execute(
                        "SELECT 1 FROM product_artifacts WHERE artifact_id=?",
                        (reference.artifact_id,),
                    ).fetchone()
                    is None
                ):
                    raise KeyError("artifact is missing")
                existing = connection.execute(
                    "SELECT * FROM product_artifact_references WHERE reference_id=?",
                    (reference.reference_id,),
                ).fetchone()
                created = existing is None
                if existing is None:
                    connection.execute(
                        "INSERT INTO product_artifact_references "
                        "(reference_id,artifact_id,owner_kind,owner_id,purpose,created_at_ns,retain_until_ns) "
                        "VALUES (?,?,?,?,?,?,?)",
                        tuple(reference.as_dict().values()),
                    )
                elif self._reference_from_row(existing) != reference:
                    raise ProductArtifactConflict(
                        "reference_id was already used with different immutable input"
                    )
                connection.execute("COMMIT")
                return reference, created
            except BaseException:
                if connection.in_transaction:
                    connection.execute("ROLLBACK")
                raise

    def add_reference(
        self, reference: ProductArtifactReference
    ) -> ProductArtifactReference:
        ensured, _created = self.ensure_reference(reference)
        return ensured

    @staticmethod
    def _reference_from_row(row: sqlite3.Row) -> ProductArtifactReference:
        return ProductArtifactReference(
            reference_id=row["reference_id"],
            artifact_id=row["artifact_id"],
            owner_kind=row["owner_kind"],
            owner_id=row["owner_id"],
            purpose=row["purpose"],
            created_at_ns=int(row["created_at_ns"]),
            retain_until_ns=(
                None if row["retain_until_ns"] is None else int(row["retain_until_ns"])
            ),
        )

    def get_reference(self, reference_id: str) -> ProductArtifactReference | None:
        """Return one exact immutable reference without scanning owner prefixes."""

        normalized = _opaque_id(reference_id, "reference_id")
        with self._connection() as connection:
            row = connection.execute(
                "SELECT * FROM product_artifact_references WHERE reference_id=?",
                (normalized,),
            ).fetchone()
        return None if row is None else self._reference_from_row(row)

    def references(
        self, artifact_id: str, *, limit: int = 1000
    ) -> tuple[ProductArtifactReference, ...]:
        normalized = _artifact_id(artifact_id)
        if (
            isinstance(limit, bool)
            or not isinstance(limit, int)
            or not 1 <= limit <= MAX_ARTIFACT_REFERENCES
        ):
            raise ValueError("reference limit is invalid")
        with self._connection() as connection:
            rows = connection.execute(
                "SELECT * FROM product_artifact_references WHERE artifact_id=? "
                "ORDER BY created_at_ns,reference_id LIMIT ?",
                (normalized, limit + 1),
            ).fetchall()
        if len(rows) > limit:
            raise ProductArtifactError("artifact references exceed the requested bound")
        return tuple(self._reference_from_row(row) for row in rows)

    def remove_reference(
        self,
        reference_id: str,
        *,
        expected_artifact_id: str,
        now_ns: int | None = None,
    ) -> bool:
        normalized_reference = _opaque_id(reference_id, "reference_id")
        normalized_artifact = _artifact_id(expected_artifact_id)
        if normalized_reference.startswith("curation-pin:"):
            raise ValueError(
                "curation reference identities are reserved to the curation authority"
            )
        observed_at = time.time_ns() if now_ns is None else _positive(now_ns, "now_ns")
        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                row = connection.execute(
                    "SELECT artifact_id,owner_kind,owner_id,retain_until_ns "
                    "FROM product_artifact_references "
                    "WHERE reference_id=?",
                    (normalized_reference,),
                ).fetchone()
                if row is None:
                    connection.execute("COMMIT")
                    return False
                if row["artifact_id"] != normalized_artifact:
                    raise ProductArtifactConflict(
                        "reference belongs to another artifact"
                    )
                if row["owner_kind"] == "curation" or str(
                    row["owner_id"]
                ).startswith("curation-owner:"):
                    raise ValueError(
                        "curation reference identities are reserved to the curation authority"
                    )
                if (
                    row["retain_until_ns"] is not None
                    and int(row["retain_until_ns"]) > observed_at
                ):
                    raise ProductArtifactConflict(
                        "artifact reference is inside retention"
                    )
                connection.execute(
                    "DELETE FROM product_artifact_references WHERE reference_id=?",
                    (normalized_reference,),
                )
                connection.execute("COMMIT")
                return True
            except BaseException:
                if connection.in_transaction:
                    connection.execute("ROLLBACK")
                raise

    def related(
        self, artifact_id: str, *, limit: int = 10_000
    ) -> tuple[ProductArtifactManifest, ...]:
        normalized = _artifact_id(artifact_id)
        if (
            isinstance(limit, bool)
            or not isinstance(limit, int)
            or not 1 <= limit <= 10_000
        ):
            raise ValueError("related artifact limit is invalid")
        with self._connection() as connection:
            connection.execute("BEGIN")
            try:
                target_row = connection.execute(
                    "SELECT * FROM product_artifacts WHERE artifact_id=?",
                    (normalized,),
                ).fetchone()
                if target_row is None:
                    raise KeyError("artifact is missing")
                self._manifest_from_row(target_row)
                rows = connection.execute(
                    "WITH related_ids(artifact_id) AS ("
                    "SELECT parent_artifact_id FROM product_artifact_lineage "
                    "WHERE child_artifact_id=? UNION "
                    "SELECT child_artifact_id FROM product_artifact_lineage "
                    "WHERE parent_artifact_id=?"
                    ") SELECT artifact.* FROM related_ids "
                    "JOIN product_artifacts AS artifact USING (artifact_id) "
                    "ORDER BY artifact.artifact_id COLLATE BINARY LIMIT ?",
                    (normalized, normalized, limit + 1),
                ).fetchall()
                if len(rows) > limit:
                    raise ProductArtifactError(
                        "related artifacts exceed the requested bound"
                    )
                manifests = tuple(self._manifest_from_row(row) for row in rows)
                connection.execute("COMMIT")
            except BaseException:
                if connection.in_transaction:
                    connection.execute("ROLLBACK")
                raise
        return manifests

    def _finish_tombstoned_deletion(self, artifact_id: str, *, verified_unlink=None) -> None:
        """Finish durable blob cleanup after deletion, or safely defer on failure.

        The immediate SQLite transaction serializes cleanup with imports and
        deletes using this store. On Windows, an open transfer may make
        ``unlink`` fail; the tombstone remains intact so an exact later retry
        can finish cleanup after the handle closes.
        """

        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                if (
                    connection.execute(
                        "SELECT 1 FROM product_artifacts WHERE artifact_id=?",
                        (artifact_id,),
                    ).fetchone()
                    is not None
                ):
                    connection.execute(
                        "DELETE FROM product_artifact_deletions WHERE artifact_id=?",
                        (artifact_id,),
                    )
                    connection.execute("COMMIT")
                    return
                deleted = connection.execute(
                    "SELECT manifest_json FROM product_artifact_deletions "
                    "WHERE artifact_id=?",
                    (artifact_id,),
                ).fetchone()
                if deleted is None:
                    connection.execute("COMMIT")
                    return
                manifest = self._decode_manifest_blob(deleted["manifest_json"])
                if manifest.artifact_id != artifact_id:
                    raise ProductArtifactIntegrityError(
                        "artifact tombstone identity differs"
                    )
                target = self.root / manifest.relative_path
                try:
                    mode = target.lstat().st_mode
                except FileNotFoundError:
                    connection.execute("COMMIT")
                    return
                if stat.S_ISLNK(mode) or not stat.S_ISREG(mode):
                    raise ProductArtifactIntegrityError(
                        "artifact deletion target is unsafe"
                    )
                if verified_unlink is None:
                    target.unlink()
                else:
                    verified_unlink(target)
                self._fsync_directory(target.parent)
                connection.execute("COMMIT")
            except BaseException:
                if connection.in_transaction:
                    connection.execute("ROLLBACK")
                raise

    def delete(
        self,
        artifact_id: str,
        *,
        confirmation: str,
        now_ns: int | None = None,
        hub_download_sha256: str | None = None,
        verified_unlink=None,
    ) -> bool:
        normalized = _artifact_id(artifact_id)
        if confirmation != f"delete:{normalized}":
            raise ValueError("artifact deletion requires exact confirmation")
        observed_at = time.time_ns() if now_ns is None else _positive(now_ns, "now_ns")
        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                artifact_row = connection.execute(
                    "SELECT * FROM product_artifacts WHERE artifact_id=?", (normalized,)
                ).fetchone()
                if artifact_row is None:
                    deleted = connection.execute(
                        "SELECT 1 FROM product_artifact_deletions WHERE artifact_id=?",
                        (normalized,),
                    ).fetchone()
                    if deleted is None:
                        raise KeyError("artifact is missing")
                else:
                    manifest = self._manifest_from_row(artifact_row)
                    if hub_download_sha256 is not None:
                        if manifest.sha256 != hub_download_sha256:
                            raise ProductArtifactConflict("The downloaded artifact changed")
                        released = connection.execute(
                            "DELETE FROM product_artifact_references WHERE reference_id=? AND artifact_id=? "
                            "AND owner_kind='system' AND owner_id='model-hub' AND purpose='downloaded-model'",
                            ("model-hub/" + hub_download_sha256, normalized))
                        if released.rowcount != 1:
                            raise ProductArtifactConflict("The Model Hub no longer owns this artifact")
                    # storage-engine rework: the import mark records that a person uploaded these bytes; it is
                    # not a hold, so the person can still delete their own upload. It goes in this transaction.
                    reference = connection.execute(
                        "SELECT 1 FROM product_artifact_references "
                        "WHERE artifact_id=? AND (? OR NOT (owner_kind='system' AND owner_id=?)) LIMIT 1",
                        (normalized, hub_download_sha256 is not None, IMPORT_MARK_OWNER),
                    ).fetchone()
                    if reference is not None:
                        raise ProductArtifactConflict("artifact is still referenced")
                    child = connection.execute(
                        "SELECT 1 FROM product_artifact_lineage "
                        "WHERE parent_artifact_id=? LIMIT 1",
                        (normalized,),
                    ).fetchone()
                    if child is not None:
                        raise ProductArtifactConflict("artifact is retained by lineage")
                    connection.execute(
                        "DELETE FROM product_artifact_references WHERE artifact_id=? "
                        "AND owner_kind='system' AND owner_id=?",
                        (normalized, IMPORT_MARK_OWNER),
                    )
                    connection.execute(
                        "DELETE FROM product_artifact_lineage "
                        "WHERE child_artifact_id=?",
                        (normalized,),
                    )
                    connection.execute(
                        "DELETE FROM product_artifacts WHERE artifact_id=?",
                        (normalized,),
                    )
                    self._advance_inventory_revision(connection)
                    connection.execute(
                        "INSERT INTO product_artifact_deletions "
                        "(artifact_id,manifest_json,deleted_at_ns) VALUES (?,?,?) "
                        "ON CONFLICT(artifact_id) DO UPDATE SET "
                        "manifest_json=excluded.manifest_json,"
                        "deleted_at_ns=excluded.deleted_at_ns",
                        (
                            normalized,
                            _canonical_json(manifest.as_dict()),
                            observed_at,
                        ),
                    )
                connection.execute("COMMIT")
            except BaseException:
                if connection.in_transaction:
                    connection.execute("ROLLBACK")
                raise
        self._finish_tombstoned_deletion(normalized, verified_unlink=verified_unlink)
        self._forget_verified_blob(normalized)
        return True

    @contextmanager
    def generation_scan(
        self, *, cancel_check: Callable[[], bool] | None = None, category: str = "all"
    ) -> Iterator[tuple[int, int, int, Iterator[dict[str, Any]]]]:
        """Library media and export bundles oldest first, with what keeps each one.

        Read-only, one read transaction, rows streamed (the retention_scan set and
        categories). Each row carries its references as (owner_kind, owner_id,
        retain_until_ns), or None when it has more than
        MAX_GENERATION_SCAN_REFERENCES; whether an active curation (tags,
        collections or notes) exists; whether it is a lineage parent; and
        whether it is a person's file (producer in IMPORTED_PRODUCERS, or the
        mark_imported reference). The
        storage cleanup engine decides from these which items
        release_finished_generation may take; that step checks again itself.
        """
        if cancel_check is not None and not callable(cancel_check):
            raise TypeError("cancel_check must be callable or null")
        media_type = "lower(json_extract(CAST(a.manifest_json AS TEXT), '$.media_type'))"
        if not isinstance(category, str) or category not in {"all", "image", "audio", "video", "browser", "exports"}:
            raise ValueError("Unknown media storage category")
        family = f"substr({media_type}, 1, instr({media_type}, '/') - 1)"
        producer = "json_extract(CAST(a.manifest_json AS TEXT), '$.producer')"
        category_sql = (f"CASE WHEN {producer}='artifacts.export_bundle' THEN 'exports' "
                        f"WHEN {producer}='browser.control' THEN 'browser' ELSE {family} END")
        source = (f"FROM product_artifacts AS a WHERE ({family} IN ('image','audio','video') "
                  f"OR {producer}='artifacts.export_bundle') ")
        parameters: tuple[str, ...] = () if category == "all" else (category,)
        if category != "all":
            source += f"AND ({category_sql})=? "
        bound = MAX_GENERATION_SCAN_REFERENCES
        interrupted = False

        def check_progress() -> int:
            nonlocal interrupted
            interrupted = bool(cancel_check and cancel_check())
            return int(interrupted)

        with self._connection() as connection:
            connection.execute("BEGIN")
            try:
                revision_row = connection.execute(
                    "SELECT revision FROM product_artifact_inventory WHERE singleton=1"
                ).fetchone()
                if revision_row is None:
                    raise ProductArtifactIntegrityError("artifact inventory revision is missing")
                connection.set_progress_handler(check_progress, 1000)
                totals = connection.execute(
                    "SELECT COUNT(*) AS count, COALESCE(SUM(a.size_bytes),0) AS bytes " + source, parameters
                ).fetchone()
                rows = connection.execute(
                    f"SELECT a.artifact_id, a.size_bytes, a.created_at_ns, {category_sql} AS category, "
                    f"{producer} AS producer, {_IMPORT_MARK_SQL.format('a.artifact_id')} AS import_mark, "
                    "CASE WHEN (SELECT COUNT(*) FROM (SELECT 1 FROM product_artifact_references AS c "
                    f"WHERE c.artifact_id=a.artifact_id LIMIT {bound + 1})) > {bound} THEN NULL ELSE "
                    "(SELECT json_group_array(json_array(r.owner_kind, r.owner_id, r.retain_until_ns)) "
                    "FROM product_artifact_references AS r WHERE r.artifact_id=a.artifact_id) END AS refs, "
                    "EXISTS(SELECT 1 FROM product_artifact_curations AS k "
                    "WHERE k.artifact_id=a.artifact_id AND k.active=1) AS curated, "
                    "EXISTS(SELECT 1 FROM product_artifact_lineage AS l "
                    "WHERE l.parent_artifact_id=a.artifact_id) AS lineage_parent "
                    + source + "ORDER BY a.created_at_ns, a.artifact_id COLLATE BINARY", parameters
                )

                def stream() -> Iterator[dict[str, Any]]:
                    for row in rows:
                        refs = None if row["refs"] is None else tuple(
                            (str(kind), str(owner), None if until is None else int(until))
                            for kind, owner, until in json.loads(row["refs"]))
                        yield {"artifact_id": row["artifact_id"], "size_bytes": int(row["size_bytes"]),
                               "created_at_ns": int(row["created_at_ns"]), "category": row["category"],
                               "references": refs, "curated": bool(row["curated"]),
                               "lineage_parent": bool(row["lineage_parent"]),
                               "imported": row["producer"] in IMPORTED_PRODUCERS or bool(row["import_mark"])}

                yield int(revision_row["revision"]), int(totals["count"]), int(totals["bytes"]), stream()
                rows.close()
                connection.set_progress_handler(None, 0)
                connection.execute("COMMIT")
            except BaseException as error:
                connection.set_progress_handler(None, 0)
                if connection.in_transaction:
                    connection.execute("ROLLBACK")
                if interrupted and isinstance(error, sqlite3.OperationalError):
                    raise ProductArtifactCancellationError("generation scan was cancelled") from error
                raise

    def release_finished_generation(
        self,
        artifact_id: str,
        *,
        owner_states: Mapping[tuple[str, str], str],
        confirmation: str,
        now_ns: int | None = None,
    ) -> dict[str, Any]:
        """Delete one library media item whose only holds are finished generation work.

        Owner decision 1 (bug F7): a finished operation's or job's own reference
        does not protect its media. Only generated media: its producer is not in
        IMPORTED_PRODUCERS ("imported") and at least one reference of kind
        ``operation`` or ``job`` records the work that made or used it (none:
        "no_generation_record"). In one IMMEDIATE transaction this reads every
        reference again and, only when each one is of kind ``operation`` or
        ``job``, is past any ``retain_until_ns``, and has its owner marked
        ``ended`` in ``owner_states`` (the caller's reading of the owners'
        durable state; a missing owner counts as unknown), and the item is not
        curated and not a lineage parent, removes those references and the item
        with its tombstone. Anything else keeps the item and says why; nothing
        is changed then. ``delete`` is unchanged: it still refuses any
        referenced item for every other caller. An item already gone whose
        tombstone remains (a crash after an earlier commit) has its blob
        removed now, as ``delete`` does, and says "finished_earlier_deletion".
        """
        normalized = _artifact_id(artifact_id)
        if confirmation != f"release-finished:{normalized}":
            raise ValueError("finished generation release requires exact confirmation")
        if not isinstance(owner_states, Mapping):
            raise TypeError("owner_states must be a mapping")
        states: dict[tuple[str, str], str] = {}
        for key, value in owner_states.items():
            if (
                not isinstance(key, tuple)
                or len(key) != 2
                or key[0] not in _GENERATION_OWNER_KINDS
                or not isinstance(key[1], str)
                or value not in GENERATION_OWNER_STATES
            ):
                raise ValueError("owner_states must map (operation|job, owner_id) to ended, active or unknown")
            states[key] = value
        observed_at = time.time_ns() if now_ns is None else _positive(now_ns, "now_ns")
        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                artifact_row = connection.execute(
                    "SELECT * FROM product_artifacts WHERE artifact_id=?", (normalized,)
                ).fetchone()
                if artifact_row is None:
                    return self._release_missing(connection, normalized)
                manifest = self._manifest_from_row(artifact_row)
                reasons: set[str] = set()
                if not _library_media(manifest):
                    reasons.add("not_library_media")
                if manifest.producer in IMPORTED_PRODUCERS or self._import_marked(connection, normalized):
                    reasons.add("imported")
                rows = connection.execute(
                    "SELECT reference_id,owner_kind,owner_id,retain_until_ns "
                    "FROM product_artifact_references WHERE artifact_id=? "
                    "ORDER BY reference_id LIMIT ?",
                    (normalized, MAX_RELEASE_REFERENCES + 1),
                ).fetchall()
                if len(rows) > MAX_RELEASE_REFERENCES:
                    reasons.add("references_over_bound")
                if not any(row["owner_kind"] in _GENERATION_OWNER_KINDS for row in rows):
                    reasons.add("no_generation_record")
                for row in rows:
                    kind = row["owner_kind"]
                    if kind == "curation":
                        reasons.add("pinned")
                    elif kind in _GENERATION_OWNER_KINDS:
                        until = row["retain_until_ns"]
                        if until is not None and int(until) > observed_at:
                            reasons.add("retained")
                        else:
                            state = states.get((kind, row["owner_id"]), "unknown")
                            if state != "ended":
                                reasons.add("owner_active" if state == "active" else "owner_unknown")
                    elif kind == "system" and row["owner_id"] == IMPORT_MARK_OWNER:
                        reasons.add("imported")  # A person's copy of content that also exists as generated work.
                    elif kind in _OWNER_KINDS:
                        reasons.add(kind)  # project, canvas, component, system
                    else:
                        reasons.add("unknown_reference")
                if connection.execute(
                    "SELECT 1 FROM product_artifact_curations WHERE artifact_id=? AND active=1 LIMIT 1",
                    (normalized,),
                ).fetchone() is not None:
                    reasons.add("curated")
                if connection.execute(
                    "SELECT 1 FROM product_artifact_lineage WHERE parent_artifact_id=? LIMIT 1",
                    (normalized,),
                ).fetchone() is not None:
                    reasons.add("lineage_parent")
                if reasons:
                    connection.execute("COMMIT")
                    ordered = sorted(reasons, key=lambda name: (
                        GENERATION_KEEP_REASONS.index(name) if name in GENERATION_KEEP_REASONS
                        else len(GENERATION_KEEP_REASONS), name))
                    return {"artifact_id": normalized, "deleted": False, "reason": ordered[0], "reasons": ordered}
                released = 0
                for row in rows:
                    released += connection.execute(
                        "DELETE FROM product_artifact_references WHERE reference_id=? AND artifact_id=?",
                        (row["reference_id"], normalized),
                    ).rowcount
                if released != len(rows):
                    raise ProductArtifactIntegrityError("generation references changed inside the release")
                self._tombstone_in(connection, normalized, manifest, observed_at)
                connection.execute("COMMIT")
            except BaseException:
                if connection.in_transaction:
                    connection.execute("ROLLBACK")
                raise
        self._finish_tombstoned_deletion(normalized)
        self._forget_verified_blob(normalized)
        return {"artifact_id": normalized, "deleted": True, "reason": "deleted", "reasons": [],
                "size_bytes": manifest.size_bytes, "released_references": released}

    def release_imported(
        self,
        artifact_id: str,
        *,
        confirmation: str,
        now_ns: int | None = None,
    ) -> dict[str, Any]:
        """Delete one library media item a person uploaded or imported, on an explicit request only.

        The storage engine's media.imported category, which keep settings never
        plan. In one IMMEDIATE transaction this checks again that the producer is
        in IMPORTED_PRODUCERS or the item carries the mark_imported reference,
        that it has no other reference of any kind (no pin, project, canvas, job
        or operation), is not curated and is not a
        lineage parent, then removes it with its tombstone. Anything else keeps
        it and says why (IMPORTED_KEEP_REASONS); nothing is changed then. A
        missing item with a remaining tombstone is finished as in
        release_finished_generation.
        """
        normalized = _artifact_id(artifact_id)
        if confirmation != f"release-imported:{normalized}":
            raise ValueError("imported media release requires exact confirmation")
        observed_at = time.time_ns() if now_ns is None else _positive(now_ns, "now_ns")
        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                artifact_row = connection.execute(
                    "SELECT * FROM product_artifacts WHERE artifact_id=?", (normalized,)
                ).fetchone()
                if artifact_row is None:
                    return self._release_missing(connection, normalized)
                manifest = self._manifest_from_row(artifact_row)
                reasons = []
                if not _library_media(manifest):
                    reasons.append("not_library_media")
                if manifest.producer not in IMPORTED_PRODUCERS and not self._import_marked(connection, normalized):
                    reasons.append("not_imported")
                for reason, query in (
                    ("referenced", "SELECT 1 FROM product_artifact_references WHERE artifact_id=? AND NOT "
                                   "(owner_kind='system' AND owner_id='" + IMPORT_MARK_OWNER + "') LIMIT 1"),
                    ("curated", "SELECT 1 FROM product_artifact_curations WHERE artifact_id=? AND active=1 LIMIT 1"),
                    ("lineage_parent", "SELECT 1 FROM product_artifact_lineage WHERE parent_artifact_id=? LIMIT 1"),
                ):
                    if connection.execute(query, (normalized,)).fetchone() is not None:
                        reasons.append(reason)
                if reasons:
                    connection.execute("COMMIT")
                    return {"artifact_id": normalized, "deleted": False, "reason": reasons[0], "reasons": reasons}
                connection.execute(
                    "DELETE FROM product_artifact_references WHERE artifact_id=? AND owner_kind='system' "
                    "AND owner_id=?", (normalized, IMPORT_MARK_OWNER))
                self._tombstone_in(connection, normalized, manifest, observed_at)
                connection.execute("COMMIT")
            except BaseException:
                if connection.in_transaction:
                    connection.execute("ROLLBACK")
                raise
        self._finish_tombstoned_deletion(normalized)
        self._forget_verified_blob(normalized)
        return {"artifact_id": normalized, "deleted": True, "reason": "deleted", "reasons": [],
                "size_bytes": manifest.size_bytes, "released_references": 0}

    def mark_imported(self, artifact_id: str, *, producer: str) -> ProductArtifactReference | None:
        """Record that a person uploaded or imported this content (``producer``, one of IMPORTED_PRODUCERS) when the
        stored manifest names another producer, which happens when the same bytes already existed. Idempotent; None
        when the manifest already names an import producer (nothing to record)."""
        normalized = _artifact_id(artifact_id)
        if producer not in IMPORTED_PRODUCERS:
            raise ValueError("producer is not an upload or import producer")
        manifest = self.require(normalized)
        if manifest.producer in IMPORTED_PRODUCERS:
            return None
        reference_id = f"{IMPORT_MARK_OWNER}:{manifest.sha256}"
        existing = self.get_reference(reference_id)
        if existing is None:
            try:
                return self.add_reference(ProductArtifactReference(
                    reference_id, normalized, "system", IMPORT_MARK_OWNER, IMPORT_MARK_OWNER, time.time_ns(), None))
            except ProductArtifactConflict:
                existing = self.get_reference(reference_id)  # Another caller marked it first.
        if existing is None or existing.artifact_id != normalized or existing.owner_kind != "system" or (
                existing.owner_id != IMPORT_MARK_OWNER):
            raise ProductArtifactConflict("import mark identity differs")
        return existing

    @staticmethod
    def _import_marked(connection, normalized: str) -> bool:
        return connection.execute(
            "SELECT " + _IMPORT_MARK_SQL.format("?"), (normalized,)).fetchone()[0] == 1

    def _tombstone_in(self, connection, normalized: str, manifest: Any, observed_at: int) -> None:
        """Inside the caller's IMMEDIATE transaction, after its checks: the item's row goes, its tombstone stays."""
        connection.execute(
            "DELETE FROM product_artifact_lineage WHERE child_artifact_id=?", (normalized,)
        )
        connection.execute("DELETE FROM product_artifacts WHERE artifact_id=?", (normalized,))
        self._advance_inventory_revision(connection)
        connection.execute(
            "INSERT INTO product_artifact_deletions "
            "(artifact_id,manifest_json,deleted_at_ns) VALUES (?,?,?) "
            "ON CONFLICT(artifact_id) DO UPDATE SET "
            "manifest_json=excluded.manifest_json,"
            "deleted_at_ns=excluded.deleted_at_ns",
            (normalized, _canonical_json(manifest.as_dict()), observed_at),
        )

    def cleaned_at_ns(self, artifact_id: str) -> int | None:
        """storage-keep: when an item that is no longer here was removed (its tombstone: a storage cleanup, the
        keeper or a deletion), so whatever still lists the work that made it can say "media cleaned" instead of a
        broken link. None while the item exists, when it never existed, or for an identity that is not valid."""
        try:
            normalized = _artifact_id(artifact_id)
        except (TypeError, ValueError):
            return None
        with self._connection() as connection:
            row = connection.execute(
                "SELECT deletion.deleted_at_ns FROM product_artifact_deletions AS deletion "
                "WHERE deletion.artifact_id=? AND NOT EXISTS "
                "(SELECT 1 FROM product_artifacts AS artifact WHERE artifact.artifact_id=deletion.artifact_id)",
                (normalized,),
            ).fetchone()
        return None if row is None else int(row["deleted_at_ns"])

    def _release_missing(self, connection, normalized: str) -> dict[str, Any]:
        """The item's row is gone (the caller's IMMEDIATE transaction; this commits it). With a tombstone left by an
        earlier deletion that stopped before its blob went (a crash after the commit), finish it as ``delete`` does
        and say so; without one, the item is simply missing."""
        tombstone = connection.execute(
            "SELECT manifest_json FROM product_artifact_deletions WHERE artifact_id=?", (normalized,)
        ).fetchone()
        connection.execute("COMMIT")
        missing = {"artifact_id": normalized, "deleted": False, "reason": "missing", "reasons": ["missing"]}
        if tombstone is None:
            return missing
        earlier = self._decode_manifest_blob(tombstone["manifest_json"])
        target = self.root / earlier.relative_path
        if not os.path.lexists(target):
            return missing  # The earlier deletion finished; nothing is left to do.
        self._finish_tombstoned_deletion(normalized)
        self._forget_verified_blob(normalized)
        removed = not os.path.lexists(target)
        reason = "finished_earlier_deletion" if removed else "earlier_deletion_unfinished"
        return {"artifact_id": normalized, "deleted": False, "reason": reason, "reasons": [reason],
                "blob_removed": removed, "size_bytes": earlier.size_bytes if removed else 0}


class _BytesReader:
    def __init__(self, content: bytes) -> None:
        self._content = content
        self._offset = 0

    def read(self, size: int = -1) -> bytes:
        if size < 0:
            size = len(self._content) - self._offset
        start = self._offset
        self._offset = min(len(self._content), start + size)
        return self._content[start : self._offset]

    def __enter__(self) -> "_BytesReader":
        return self

    def __exit__(self, *_: Any) -> None:
        return None


__all__ = [
    "ARTIFACT_TRANSFER_CHUNK_BYTES",
    "DEFAULT_MAX_PRODUCT_ARTIFACT_BYTES",
    "GENERATION_KEEP_REASONS",
    "IMPORTED_KEEP_REASONS",
    "IMPORT_MARK_OWNER",
    "IMPORTED_PRODUCERS",
    "GENERATION_OWNER_STATES",
    "MAX_ARTIFACT_DIRECTORY_PAGE",
    "MAX_ARTIFACT_CURATION_PAGE",
    "MAX_ARTIFACT_CURATION_REPLAY_RECEIPTS",
    "MAX_ARTIFACT_CURATION_RESPONSE_BYTES",
    "MAX_ARTIFACT_MANIFEST_BYTES",
    "MAX_ARTIFACT_PARENTS",
    "MAX_ARTIFACT_REFERENCES",
    "MAX_GENERATION_SCAN_REFERENCES",
    "MAX_RELEASE_REFERENCES",
    "MAX_VERIFIED_ARTIFACT_CACHE_ENTRIES",
    "PRODUCT_ARTIFACT_SCHEMA_VERSION",
    "PRODUCT_ARTIFACT_STORE_SCHEMA_VERSION",
    "ProductArtifactCancellationError",
    "ProductArtifactConflict",
    "ProductArtifactCurationCollectionCount",
    "ProductArtifactCurationCollectionPage",
    "ProductArtifactCurationEntry",
    "ProductArtifactCurationPage",
    "ProductArtifactDirectoryPage",
    "ProductArtifactError",
    "ProductArtifactIntegrityError",
    "ProductArtifactManifest",
    "ProductArtifactReference",
    "ProductArtifactStore",
]
