"""Typed VME project and timeline services below Agent Rocko's one ingress.

The donor VME bridge remains reference material.  This module owns the Linux
product boundary: immutable artifact identities, optimistic project revisions,
durable idempotency receipts, ordered project events, and content-free logs.
"""

from __future__ import annotations

import base64
import binascii
import copy
import hashlib
import json
import os
import re
import sqlite3
import stat
import threading
import time
import uuid
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from vme_core import (
    DONOR_COMMIT as VME_RENDER_CONTRACT_DONOR_COMMIT,
    build_preflight as build_vme_render_preflight,
    contract_digest as vme_render_contract_digest,
    new_manifest as new_vme_render_manifest,
    public_contract as public_vme_render_contract,
)

from .application_services import (
    ApplicationCapabilityStatus,
    ApplicationServiceBinding,
    ApplicationServiceContext,
    ApplicationServiceError,
    ApplicationServiceStreamEvent,
)
from .log_failure_note import note_failure
from .media_type_compatibility import same_verified_media_type
from .operation_debug_log import OperationDebugLog
from .contract_spine.json_value import thaw_json_value
from .product_artifacts import (
    ProductArtifactCancellationError,
    ProductArtifactConflict,
    ProductArtifactError,
    ProductArtifactManifest,
    ProductArtifactReference,
    ProductArtifactStore,
)
from .vme_track_mix import remap_track_references
from .vme_project_store import (
    AgentRockoVmeProjectStore,
    MAX_VME_CLIPS,
    MAX_VME_MEDIA_ITEMS,
    MAX_VME_TRACKS,
    MAX_VME_TRANSITIONS,
    VME_PROJECT_SCHEMA,
    VME_PROJECT_VERSION,
    VmeProjectConflictError,
    empty_vme_project,
)
from .vme_media_upload import (
    MAX_CHUNK_BYTES as MAX_VME_UPLOAD_CHUNK_BYTES,
    MAX_UPLOAD_BYTES as MAX_VME_UPLOAD_BYTES,
    VmeMediaUploadError,
    VmeMediaUploadStore,
)
from .vme_ffmpeg_compiler import (
    VmeFfmpegCompileError,
    vme_ffmpeg_compiler_capabilities,
)
from .vme_render_runtime import (
    VmeProjectRenderRuntime,
    VmeRenderCapacity,
    VmeRenderConflict,
    VmeRenderRuntimeError,
)
from .vme_subtitles import (
    MAX_VME_SUBTITLE_CUES,
    MAX_VME_SUBTITLE_SOURCE_BYTES,
    VmeSubtitleError,
    build_subtitle_clips,
    normalize_subtitle_clip,
    normalize_subtitle_cues,
    normalize_subtitle_offset,
    normalize_subtitle_style,
    parse_srt_subtitles,
)
from .vme_tts_sidecars import (
    VmeTtsSidecar, collect_vme_tts_sidecars, validate_vme_tts_sidecar_manifest,
)
from .vme_production import (
    MAX_VME_PRODUCTION_AUDIO_TRACKS,
    MAX_VME_PRODUCTION_SHOTS,
    VME_PRODUCTION_SCHEMA,
    build_vme_production_project,
)


VME_APPLICATION_STORE_SCHEMA_VERSION = 1
VME_TIMELINE_COMMAND_SCHEMA_VERSION = 1
MAX_VME_EVENT_PAGE = 1_000
MAX_VME_COMMAND_BYTES = 8 * 1024 * 1024
# Cascaded layer deletes and duplicates can touch every clip of a layer.
MAX_VME_COMPOUND_COMMANDS = 20_000
MAX_VME_EVENT_BYTES = 8 * 1024 * 1024
MAX_VME_INLINE_MEDIA_BYTES = 5 * 1024 * 1024
MAX_VME_INLINE_MEDIA_BASE64_CHARS = 4 * ((MAX_VME_INLINE_MEDIA_BYTES + 2) // 3)

VME_INLINE_MEDIA_TYPES = frozenset(
    {
        "audio/aac",
        "audio/flac",
        "audio/mp4",
        "audio/mpeg",
        "audio/ogg",
        "audio/opus",
        "audio/wav",
        "audio/webm",
        "audio/x-flac",
        "audio/x-m4a",
        "audio/x-wav",
        "image/bmp",
        "image/gif",
        "image/jpeg",
        "image/png",
        "image/tiff",
        "image/webp",
        "video/mp4",
        "video/quicktime",
        "video/webm",
        "video/x-matroska",
        "video/x-msvideo",
    }
)

_OPAQUE_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/-]{0,255}$")
_ENTITY_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,95}$")
_ARTIFACT_ID = re.compile(r"^sha256:[0-9a-f]{64}$")
_SHA256 = re.compile(r"^[0-9a-f]{64}$")
_COMMAND_TYPES = frozenset(
    {
        "register_artifact",
        "remove_media",
        "insert_artifact_clip",
        "add_track",
        "update_track",
        "remove_track",
        "renumber_tracks",
        "duplicate_track",
        "add_clip",
        "update_clip",
        "move_clip",
        "remove_clip",
        "resolve_placeholder",
        "add_transition",
        "update_transition",
        "remove_transition",
        "replace_timeline",
        "set_output",
        "set_subtitle_clips",
        "add_graphic_card",
        "set_audio_ducking",
        "compound",
    }
)


def _canonical_bytes(value: Any, *, maximum: int = MAX_VME_COMMAND_BYTES) -> bytes:
    try:
        encoded = json.dumps(
            thaw_json_value(value),
            ensure_ascii=False,
            allow_nan=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
    except (RecursionError, TypeError, ValueError) as exc:
        raise ValueError("VME value must contain finite JSON") from exc
    if not encoded or len(encoded) > maximum:
        raise ValueError("VME value exceeds its byte limit")
    return encoded


def _clone(value: Any) -> Any:
    return json.loads(_canonical_bytes(value))


def _hash(value: Any) -> str:
    return hashlib.sha256(_canonical_bytes(value)).hexdigest()


def _opaque(value: Any, field: str, *, maximum: int = 256) -> str:
    if (
        not isinstance(value, str)
        or len(value) > maximum
        or _OPAQUE_ID.fullmatch(value) is None
    ):
        raise ApplicationServiceError(
            "vme.invalid_request", f"{field} must be a bounded opaque identifier"
        )
    return value


def _entity(value: Any, field: str) -> str:
    if not isinstance(value, str) or _ENTITY_ID.fullmatch(value) is None:
        raise ApplicationServiceError(
            "vme.invalid_request", f"{field} must be a bounded entity identifier"
        )
    return value


def _text(value: Any, field: str, *, maximum: int = 255) -> str:
    if not isinstance(value, str) or not value or len(value) > maximum:
        raise ApplicationServiceError(
            "vme.invalid_request", f"{field} must be bounded nonempty text"
        )
    return value


def _integer(value: Any, field: str, *, minimum: int, maximum: int) -> int:
    if (
        isinstance(value, bool)
        or not isinstance(value, int)
        or not minimum <= value <= maximum
    ):
        raise ApplicationServiceError(
            "vme.invalid_request", f"{field} is outside its allowed range"
        )
    return value


def _fields(payload: Mapping[str, Any], allowed: set[str]) -> None:
    unexpected = sorted(set(payload) - allowed)
    if unexpected:
        raise ApplicationServiceError(
            "vme.invalid_request",
            "VME request contains unsupported fields: " + ", ".join(unexpected),
        )


def _ensure_request_active(context: ApplicationServiceContext) -> None:
    if context.deadline_expired():
        raise ApplicationServiceError(
            "vme.deadline_exceeded",
            "VME request deadline expired",
            status=408,
        )
    if context.cancelled():
        raise ApplicationServiceError(
            "vme.request_cancelled",
            "VME request was cancelled",
            status=409,
        )


def _matches_declared_media_type(media_type: str, content: bytes) -> bool:
    if media_type == "image/png":
        return content.startswith(b"\x89PNG\r\n\x1a\n")
    if media_type == "image/jpeg":
        return content.startswith(b"\xff\xd8\xff")
    if media_type == "image/gif":
        return content.startswith((b"GIF87a", b"GIF89a"))
    if media_type == "image/webp":
        return (
            len(content) >= 12
            and content.startswith(b"RIFF")
            and content[8:12] == b"WEBP"
        )
    if media_type == "image/bmp":
        return content.startswith(b"BM")
    if media_type == "image/tiff":
        return content.startswith((b"II*\x00", b"MM\x00*"))
    if media_type in {"audio/wav", "audio/x-wav"}:
        return (
            len(content) >= 12
            and content[:4] in {b"RIFF", b"RF64"}
            and content[8:12] == b"WAVE"
        )
    if media_type in {"audio/flac", "audio/x-flac"}:
        return content.startswith(b"fLaC")
    if media_type in {"audio/ogg", "audio/opus"}:
        return content.startswith(b"OggS")
    if media_type == "audio/mpeg":
        return content.startswith(b"ID3") or (
            len(content) >= 2 and content[0] == 0xFF and content[1] & 0xE0 == 0xE0
        )
    if media_type == "audio/aac":
        return len(content) >= 2 and content[0] == 0xFF and content[1] & 0xF6 == 0xF0
    if media_type in {
        "audio/mp4",
        "audio/x-m4a",
        "video/mp4",
        "video/quicktime",
    }:
        return len(content) >= 12 and content[4:8] == b"ftyp"
    if media_type in {"audio/webm", "video/webm", "video/x-matroska"}:
        return content.startswith(b"\x1aE\xdf\xa3")
    if media_type == "video/x-msvideo":
        return (
            len(content) >= 12
            and content.startswith(b"RIFF")
            and content[8:12] == b"AVI "
        )
    return False


def _decode_inline_media(
    context: ApplicationServiceContext,
    payload: Mapping[str, Any],
) -> tuple[bytes, str, int, str]:
    _ensure_request_active(context)
    encoding = _text(payload.get("content_encoding"), "content_encoding", maximum=16)
    if encoding != "base64":
        raise ApplicationServiceError(
            "vme.invalid_request",
            "content_encoding must be base64",
        )
    media_type = _text(payload.get("media_type"), "media_type", maximum=64).lower()
    if media_type not in VME_INLINE_MEDIA_TYPES:
        raise ApplicationServiceError(
            "vme.media_type_unsupported",
            "media_type is not allowed for VME ingestion",
            status=415,
        )
    size_bytes = _integer(
        payload.get("size_bytes"),
        "size_bytes",
        minimum=1,
        maximum=MAX_VME_INLINE_MEDIA_BYTES,
    )
    sha256 = _text(payload.get("sha256"), "sha256", maximum=64).lower()
    if _SHA256.fullmatch(sha256) is None:
        raise ApplicationServiceError(
            "vme.invalid_request",
            "sha256 must be a lowercase SHA-256 digest",
        )
    encoded = payload.get("content")
    expected_chars = 4 * ((size_bytes + 2) // 3)
    if (
        not isinstance(encoded, str)
        or len(encoded) != expected_chars
        or len(encoded) > MAX_VME_INLINE_MEDIA_BASE64_CHARS
    ):
        raise ApplicationServiceError(
            "vme.invalid_request",
            "base64 content length differs from declared size_bytes",
        )
    _ensure_request_active(context)
    try:
        content = base64.b64decode(encoded, validate=True)
    except (binascii.Error, UnicodeError, ValueError) as exc:
        raise ApplicationServiceError(
            "vme.invalid_request",
            "content is not canonical base64",
        ) from exc
    if base64.b64encode(content).decode("ascii") != encoded:
        raise ApplicationServiceError(
            "vme.invalid_request",
            "content is not canonical base64",
        )
    _ensure_request_active(context)
    if len(content) != size_bytes:
        raise ApplicationServiceError(
            "vme.media_size_mismatch",
            "decoded media size differs from size_bytes",
            status=409,
        )
    if hashlib.sha256(content).hexdigest() != sha256:
        raise ApplicationServiceError(
            "vme.media_hash_mismatch",
            "decoded media differs from sha256",
            status=409,
        )
    if not _matches_declared_media_type(media_type, content):
        raise ApplicationServiceError(
            "vme.media_type_mismatch",
            "media bytes do not match the declared media_type",
            status=415,
        )
    return content, media_type, size_bytes, sha256


def _selector(payload: Mapping[str, Any]) -> dict[str, str]:
    value = payload.get("project", {"kind": "current"})
    if not isinstance(value, Mapping):
        raise ApplicationServiceError(
            "vme.invalid_request", "project must be an object"
        )
    if set(value) - {"kind", "name"}:
        raise ApplicationServiceError(
            "vme.invalid_request", "project selector has unsupported fields"
        )
    kind = value.get("kind", "current")
    if kind == "current":
        if value.get("name") is not None:
            raise ApplicationServiceError(
                "vme.invalid_request", "current project cannot have a name"
            )
        return {"kind": "current"}
    if kind == "named":
        return {
            "kind": "named",
            "name": _text(value.get("name"), "project.name", maximum=96),
        }
    raise ApplicationServiceError("vme.invalid_request", "project.kind is unsupported")


def _project_key(selector: Mapping[str, str]) -> str:
    if selector["kind"] == "current":
        return "current"
    digest = hashlib.sha256(selector["name"].encode("utf-8")).hexdigest()[:32]
    return "named:" + digest


def _public_media(
    manifest: Any, media_id: str, display_name: str | None
) -> dict[str, Any]:
    value = {
        "media_id": media_id,
        "artifact_id": manifest.artifact_id,
        "sha256": manifest.sha256,
        "size_bytes": manifest.size_bytes,
        "media_type": manifest.media_type,
        "created_at_ns": manifest.created_at_ns,
        "status": "ready",
    }
    if display_name is not None:
        value["display_name"] = display_name
    return value


_ArtifactBindingKey = tuple[str, str]
_MEDIA_BINDING_KIND = "media"
_BEAT_MAP_BINDING_KIND = "vme-beat-map"
_BEAT_RECEIPT_BINDING_KIND = "vme-beat-receipt"
_TTS_SRT_BINDING_KIND = "vme-tts-srt"
_TTS_TIMING_BINDING_KIND = "vme-tts-timing"


def _artifact_ids(project: Mapping[str, Any]) -> dict[_ArtifactBindingKey, str]:
    result: dict[_ArtifactBindingKey, str] = {}
    donor = project.get("donor_import")
    if isinstance(donor, Mapping) and isinstance(donor.get("original_artifact_id"), str):
        result[("vme-donor-original", "original")] = donor["original_artifact_id"]
    for item in project.get("media_bin", []):
        if isinstance(item, Mapping):
            media_id = item.get("media_id")
            artifact_id = item.get("artifact_id")
            if isinstance(media_id, str) and isinstance(artifact_id, str):
                result[(_MEDIA_BINDING_KIND, media_id)] = artifact_id
    timeline = project.get("timeline")
    beat_sources = timeline.get("beat_sources") if isinstance(timeline, Mapping) else None
    if isinstance(beat_sources, list):
        for source in beat_sources:
            if not isinstance(source, Mapping):
                continue
            source_id = source.get("id")
            if source.get("mode") == "audio_track" and "attachments" in source:
                members = source.get("attachments")
                if not isinstance(source_id, str) or not isinstance(members, list):
                    continue
                for member in members:
                    if not isinstance(member, Mapping):
                        continue
                    clip_id = member.get("audio_clip_id")
                    if not isinstance(clip_id, str):
                        continue
                    identity = json.dumps([source_id, clip_id], separators=(",", ":"))
                    for field, kind in (("beat_map_artifact_id", _BEAT_MAP_BINDING_KIND),
                                        ("processing_receipt_artifact_id", _BEAT_RECEIPT_BINDING_KIND)):
                        artifact_id = member.get(field)
                        if not isinstance(artifact_id, str):
                            continue
                        binding = (kind, identity)
                        if binding in result:
                            raise ValueError("analyzed beat attachment clip identities must be unique")
                        result[binding] = artifact_id
                continue
            beat_map_id = source.get("beat_map_artifact_id")
            receipt_id = source.get("processing_receipt_artifact_id")
            if not all(isinstance(value, str) for value in (source_id, beat_map_id, receipt_id)):
                continue
            bindings = (
                ((_BEAT_MAP_BINDING_KIND, source_id), beat_map_id),
                ((_BEAT_RECEIPT_BINDING_KIND, source_id), receipt_id),
            )
            for binding, artifact_id in bindings:
                if binding in result:
                    raise ValueError(
                        "analyzed beat attachment source ids must be unique"
                    )
                result[binding] = artifact_id
    for sidecar in collect_vme_tts_sidecars(project):
        kind = _TTS_SRT_BINDING_KIND if sidecar.role == "srt" else _TTS_TIMING_BINDING_KIND
        identity = json.dumps([sidecar.clip_id, sidecar.audio_artifact_id], separators=(",", ":"))
        binding = (kind, identity)
        if binding in result:
            raise ValueError("Speech sidecar clip identities must be unique")
        result[binding] = sidecar.artifact_id
    return result


class VmeApplicationAuthority:
    """Coordinates project files, artifact retention, commands, and events."""

    def __init__(
        self,
        projects: AgentRockoVmeProjectStore,
        artifacts: ProductArtifactStore,
        database_path: str | Path,
        *,
        operation_log: OperationDebugLog | None = None,
    ) -> None:
        if not isinstance(projects, AgentRockoVmeProjectStore):
            raise TypeError("projects must be AgentRockoVmeProjectStore")
        if not isinstance(artifacts, ProductArtifactStore):
            raise TypeError("artifacts must be ProductArtifactStore")
        if operation_log is not None and not isinstance(
            operation_log, OperationDebugLog
        ):
            raise TypeError("operation_log must be OperationDebugLog or null")
        self.projects = projects
        self.artifacts = artifacts
        self.database_path = Path(os.path.abspath(os.fspath(database_path)))
        self.operation_log = operation_log
        self._lock = threading.RLock()
        self._prepare()
        self._initialize()
        self.media_uploads = VmeMediaUploadStore(
            self.database_path.parent / "media-uploads", artifacts,
            allowed_media_types=VME_INLINE_MEDIA_TYPES,
            signature_matches=_matches_declared_media_type,
        )

    def _prepare(self) -> None:
        self.database_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        mode = self.database_path.parent.lstat().st_mode
        if stat.S_ISLNK(mode) or not stat.S_ISDIR(mode):
            raise ValueError("VME application database parent must be a real directory")
        if self.database_path.exists() or self.database_path.is_symlink():
            mode = self.database_path.lstat().st_mode
            if stat.S_ISLNK(mode) or not stat.S_ISREG(mode):
                raise ValueError("VME application database must be a regular file")

    @contextmanager
    def _connection(self) -> Iterator[sqlite3.Connection]:
        connection = sqlite3.connect(
            self.database_path, timeout=5, isolation_level=None
        )
        try:
            connection.row_factory = sqlite3.Row
            connection.execute("PRAGMA busy_timeout=5000")
            connection.execute("PRAGMA trusted_schema=OFF")
            connection.execute("PRAGMA synchronous=FULL")
            yield connection
        finally:
            connection.close()

    def _initialize(self) -> None:
        with self._connection() as connection:
            mode = str(
                connection.execute("PRAGMA journal_mode=DELETE").fetchone()[0]
            ).lower()
            if mode != "delete":
                raise ValueError(
                    "VME application database must use DELETE journal mode"
                )
            user_version = int(connection.execute("PRAGMA user_version").fetchone()[0])
            if user_version not in (0, VME_APPLICATION_STORE_SCHEMA_VERSION):
                raise ValueError("VME application database schema is unsupported")
            connection.executescript(
                """
                BEGIN IMMEDIATE;
                CREATE TABLE IF NOT EXISTS vme_commands (
                    command_id TEXT PRIMARY KEY,
                    request_sha256 TEXT NOT NULL,
                    idempotency_sha256 TEXT NOT NULL,
                    owner_id TEXT NOT NULL,
                    capability_id TEXT NOT NULL,
                    project_key TEXT NOT NULL,
                    state TEXT NOT NULL,
                    receipt_json BLOB,
                    error_code TEXT,
                    error_message TEXT,
                    created_at_ns INTEGER NOT NULL,
                    updated_at_ns INTEGER NOT NULL
                );
                CREATE TABLE IF NOT EXISTS vme_streams (
                    project_key TEXT PRIMARY KEY,
                    generation TEXT NOT NULL,
                    last_sequence INTEGER NOT NULL
                );
                CREATE TABLE IF NOT EXISTS vme_events (
                    project_key TEXT NOT NULL,
                    sequence INTEGER NOT NULL,
                    generation TEXT NOT NULL,
                    event_json BLOB NOT NULL,
                    command_id TEXT NOT NULL,
                    created_at_ns INTEGER NOT NULL,
                    PRIMARY KEY (project_key, sequence),
                    UNIQUE (command_id)
                );
                PRAGMA user_version=1;
                COMMIT;
                """
            )
            version = int(connection.execute("PRAGMA user_version").fetchone()[0])
            if version != VME_APPLICATION_STORE_SCHEMA_VERSION:
                raise ValueError("VME application database schema is unsupported")
        if os.name != "nt":
            os.chmod(self.database_path, 0o600)

    def _log(
        self,
        event_type: str,
        *,
        outcome: str,
        command_id: str | None = None,
        project_key: str | None = None,
        details: Mapping[str, Any] | None = None,
        durable: bool = False,
    ) -> None:
        if self.operation_log is None:
            return
        correlation: dict[str, Any] = {}
        if command_id is not None:
            correlation["command_id"] = command_id
        if project_key is not None:
            correlation["project_key"] = project_key
        self.operation_log.emit(
            level="ERROR" if outcome in {"rejected", "indeterminate"} else "INFO",
            event_type=event_type,
            component="vme.application",
            message="VME application authority state changed",
            correlation=correlation,
            details=dict(details or {}),
            outcome=outcome,
            durable=durable,
        )

    def _load(self, selector: Mapping[str, str]) -> dict[str, Any]:
        if selector["kind"] == "current":
            result = self.projects.load_current()
            return {"selector": dict(selector), **result, "revision": 0}
        return {
            "selector": dict(selector),
            **self.projects.load_named(selector["name"]),
        }

    def load(self, selector: Mapping[str, str]) -> dict[str, Any]:
        result = self._load(selector)
        project = copy.deepcopy(result["project"])
        project.pop("agent_rocko_authority", None)
        return {**result, "project": project}

    def list_projects(self) -> dict[str, Any]:
        return self.projects.list_projects()

    def _expected(self, payload: Mapping[str, Any], current: Mapping[str, Any]) -> None:
        selector = current["selector"]
        if selector["kind"] == "current":
            token = payload.get("expected_change_token")
            if not isinstance(token, str) or token != current["change_token"]:
                raise VmeProjectConflictError(
                    "current project changed; reload before applying the command",
                    current_revision=0,
                    current_change_token=str(current["change_token"]),
                )
        else:
            revision = payload.get("expected_revision")
            if isinstance(revision, bool) or not isinstance(revision, int):
                raise ApplicationServiceError(
                    "vme.invalid_request", "expected_revision is required"
                )
            if revision != current["revision"]:
                raise VmeProjectConflictError(
                    "named project changed; reload before applying the command",
                    current_revision=int(current["revision"]),
                    current_change_token=str(current["change_token"]),
                )

    def _save(
        self,
        selector: Mapping[str, str],
        project: Mapping[str, Any],
        current: Mapping[str, Any],
    ) -> dict[str, Any]:
        if selector["kind"] == "current":
            return {
                "selector": dict(selector),
                **self.projects.save_current(
                    project, expected_change_token=str(current["change_token"])
                ),
                "revision": 0,
            }
        return {
            "selector": dict(selector),
            **self.projects.save_named(
                project,
                name=selector["name"],
                expected_revision=int(current["revision"]),
            ),
        }

    def _project_marker_state(
        self,
        selector: Mapping[str, str],
        *,
        command_id: str,
        request_sha256: str,
    ) -> bool | None:
        """Return true/false for an observable marker, or null when unreadable."""

        try:
            observed = self._load(selector)
        except FileNotFoundError:
            return False
        except Exception:
            return None
        marker = observed["project"].get("agent_rocko_authority")
        return bool(
            isinstance(marker, Mapping)
            and marker.get("command_id") == command_id
            and marker.get("request_sha256") == request_sha256
        )

    def _reference(
        self, project_key: str, media_id: str, artifact_id: str
    ) -> ProductArtifactReference:
        digest = hashlib.sha256(
            f"{project_key}\0{media_id}\0{artifact_id}".encode("utf-8")
        ).hexdigest()
        owner = hashlib.sha256(project_key.encode("utf-8")).hexdigest()[:40]
        return ProductArtifactReference(
            reference_id="vme-ref:" + digest[:48],
            artifact_id=artifact_id,
            owner_kind="project",
            owner_id="vme-project:" + owner,
            purpose="vme-media",
            # The reference identity is deterministic, so its immutable record
            # must also be deterministic across retries and crash recovery.
            created_at_ns=1,
            retain_until_ns=None,
        )

    def _binding_reference(
        self,
        project_key: str,
        binding: _ArtifactBindingKey,
        artifact_id: str,
    ) -> ProductArtifactReference:
        binding_kind, binding_id = binding
        if binding_kind == _MEDIA_BINDING_KIND:
            return self._reference(project_key, binding_id, artifact_id)
        if binding_kind in {_TTS_SRT_BINDING_KIND, _TTS_TIMING_BINDING_KIND, "vme-donor-original"}:
            digest = hashlib.sha256(
                ("agent-rocko.vme.tts-reference.v1\0"
                 f"{project_key}\0{binding_kind}\0{binding_id}\0{artifact_id}").encode("utf-8")
            ).hexdigest()
            owner = hashlib.sha256(project_key.encode("utf-8")).hexdigest()[:40]
            return ProductArtifactReference(
                reference_id="vme-tts-ref:" + digest[:48], artifact_id=artifact_id,
                owner_kind="project", owner_id="vme-project:" + owner,
                purpose=binding_kind, created_at_ns=1, retain_until_ns=None,
            )
        if binding_kind not in {
            _BEAT_MAP_BINDING_KIND,
            _BEAT_RECEIPT_BINDING_KIND,
        }:
            raise ValueError("VME artifact binding kind is unsupported")
        digest = hashlib.sha256(
            (
                "agent-rocko.vme.beat-reference.v1\0"
                f"{project_key}\0{binding_kind}\0{binding_id}\0{artifact_id}"
            ).encode("utf-8")
        ).hexdigest()
        owner = hashlib.sha256(project_key.encode("utf-8")).hexdigest()[:40]
        return ProductArtifactReference(
            reference_id="vme-beat-ref:" + digest[:48],
            artifact_id=artifact_id,
            owner_kind="project",
            owner_id="vme-project:" + owner,
            purpose=binding_kind,
            created_at_ns=1,
            retain_until_ns=None,
        )

    def _add_references(
        self,
        project_key: str,
        before: Mapping[_ArtifactBindingKey, str],
        after: Mapping[_ArtifactBindingKey, str],
    ) -> tuple[ProductArtifactReference, ...]:
        additions = [
            (binding, artifact_id)
            for binding, artifact_id in after.items()
            if before.get(binding) != artifact_id
        ]
        # Verify the complete candidate set before changing retention state so
        # one bad identity cannot leave a partially retained project behind.
        for binding, artifact_id in additions:
            manifest = self.artifacts.verify(artifact_id)
            if binding[0] == "vme-donor-original":
                from .vme_project_import import DONOR_PROJECT_MEDIA_TYPE
                if manifest.media_type != DONOR_PROJECT_MEDIA_TYPE:
                    raise ValueError("Original donor JSON must be an archived project artifact")
            if binding[0] in {_TTS_SRT_BINDING_KIND, _TTS_TIMING_BINDING_KIND}:
                clip_id, audio_id = json.loads(binding[1])
                sidecar = VmeTtsSidecar(
                    clip_id, "srt" if binding[0] == _TTS_SRT_BINDING_KIND else "timing",
                    artifact_id, audio_id,
                )
                validate_vme_tts_sidecar_manifest(sidecar, manifest)
        added: list[ProductArtifactReference] = []
        try:
            for binding, artifact_id in additions:
                reference, created = self.artifacts.ensure_reference(
                    self._binding_reference(project_key, binding, artifact_id)
                )
                if created:
                    added.append(reference)
        except BaseException as primary_error:
            self._rollback_added_references(added, primary_error=primary_error)
            raise
        return tuple(added)

    def _rollback_added_references(
        self,
        references: list[ProductArtifactReference]
        | tuple[ProductArtifactReference, ...],
        *,
        primary_error: BaseException,
    ) -> None:
        for reference in reversed(references):
            try:
                self.artifacts.remove_reference(
                    reference.reference_id,
                    expected_artifact_id=reference.artifact_id,
                )
            except Exception as cleanup_error:
                if hasattr(primary_error, "add_note"):
                    primary_error.add_note(
                        "VME provisional artifact-reference rollback also failed "
                        f"({type(cleanup_error).__name__})."
                    )
                try:
                    self._log(
                        "vme.reference.rollback_failed",
                        outcome="indeterminate",
                        details={
                            "reference_id_sha256": hashlib.sha256(
                                reference.reference_id.encode("utf-8")
                            ).hexdigest(),
                            "artifact_id": reference.artifact_id,
                            "error_type": type(cleanup_error).__name__,
                        },
                        durable=True,
                    )
                except Exception as observability_error:
                    if hasattr(primary_error, "add_note"):
                        primary_error.add_note(
                            "VME provisional reference rollback logging also failed "
                            f"({type(observability_error).__name__})."
                        )

    def _record_marker_uncertainty(
        self,
        primary_error: BaseException,
        *,
        command_id: str,
        project_key: str,
        action: str,
    ) -> None:
        if hasattr(primary_error, "add_note"):
            primary_error.add_note(
                f"VME project {action} failed and the durable recovery marker "
                "could not be inspected; provisional references were preserved "
                "for safe recovery."
            )
        try:
            self._log(
                "vme.project.marker_inspection_failed",
                outcome="indeterminate",
                command_id=command_id,
                project_key=project_key,
                details={
                    "action": action,
                    "primary_error_type": type(primary_error).__name__,
                    "references_preserved": True,
                },
                durable=True,
            )
        except Exception as observability_error:
            if hasattr(primary_error, "add_note"):
                primary_error.add_note(
                    "VME marker uncertainty logging also failed "
                    f"({type(observability_error).__name__})."
                )

    def _remove_references(
        self,
        project_key: str,
        before: Mapping[_ArtifactBindingKey, str],
        after: Mapping[_ArtifactBindingKey, str],
    ) -> None:
        for binding, artifact_id in before.items():
            if after.get(binding) == artifact_id:
                continue
            reference = self._binding_reference(project_key, binding, artifact_id)
            self.artifacts.remove_reference(
                reference.reference_id, expected_artifact_id=artifact_id
            )

    @staticmethod
    def _stream(connection: sqlite3.Connection, project_key: str) -> tuple[str, int]:
        row = connection.execute(
            "SELECT generation,last_sequence FROM vme_streams WHERE project_key=?",
            (project_key,),
        ).fetchone()
        if row is not None:
            return str(row["generation"]), int(row["last_sequence"])
        generation = "vme-gen-" + uuid.uuid4().hex
        connection.execute(
            "INSERT INTO vme_streams(project_key,generation,last_sequence) VALUES (?,?,0)",
            (project_key, generation),
        )
        return generation, 0

    @staticmethod
    def _command_row_error(row: sqlite3.Row) -> ApplicationServiceError:
        return ApplicationServiceError(
            str(row["error_code"] or "vme.command_rejected"),
            str(row["error_message"] or "VME command was rejected"),
            status=409,
        )

    def _reserve(
        self,
        connection: sqlite3.Connection,
        *,
        command_id: str,
        request_sha256: str,
        idempotency_sha256: str,
        owner_id: str,
        capability_id: str,
        project_key: str,
    ) -> sqlite3.Row | None:
        row = connection.execute(
            "SELECT * FROM vme_commands WHERE command_id=?", (command_id,)
        ).fetchone()
        if row is not None:
            observed = (
                row["request_sha256"],
                row["idempotency_sha256"],
                row["owner_id"],
                row["capability_id"],
                row["project_key"],
            )
            expected = (
                request_sha256,
                idempotency_sha256,
                owner_id,
                capability_id,
                project_key,
            )
            if observed != expected:
                raise ApplicationServiceError(
                    "vme.idempotency_conflict",
                    "VME command identity was reused with different input",
                    status=409,
                )
            return row
        now = max(time.time_ns(), 1)
        connection.execute(
            "INSERT INTO vme_commands VALUES (?,?,?,?,?,?,?,NULL,NULL,NULL,?,?)",
            (
                command_id,
                request_sha256,
                idempotency_sha256,
                owner_id,
                capability_id,
                project_key,
                "reserved",
                now,
                now,
            ),
        )
        return None

    def _reject(self, command_id: str, error: ApplicationServiceError) -> None:
        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            connection.execute(
                "UPDATE vme_commands SET state='rejected',error_code=?,error_message=?,updated_at_ns=? "
                "WHERE command_id=? AND state='reserved'",
                (error.code, str(error), max(time.time_ns(), 1), command_id),
            )
            connection.execute("COMMIT")

    def _complete(
        self,
        connection: sqlite3.Connection,
        *,
        command_id: str,
        project_key: str,
        receipt: Mapping[str, Any],
        event: Mapping[str, Any],
        sequence: int,
        generation: str,
    ) -> None:
        event_bytes = _canonical_bytes(event, maximum=MAX_VME_EVENT_BYTES)
        receipt_bytes = _canonical_bytes(receipt)
        connection.execute(
            "INSERT OR IGNORE INTO vme_events "
            "(project_key,sequence,generation,event_json,command_id,created_at_ns) "
            "VALUES (?,?,?,?,?,?)",
            (
                project_key,
                sequence,
                generation,
                event_bytes,
                command_id,
                max(time.time_ns(), 1),
            ),
        )
        connection.execute(
            "UPDATE vme_streams SET last_sequence=MAX(last_sequence,?) WHERE project_key=?",
            (sequence, project_key),
        )
        connection.execute(
            "UPDATE vme_commands SET state='completed',receipt_json=?,updated_at_ns=? "
            "WHERE command_id=?",
            (receipt_bytes, max(time.time_ns(), 1), command_id),
        )

    def execute(
        self,
        *,
        capability_id: str,
        owner_id: str,
        payload: Mapping[str, Any],
        transform: Callable[
            [dict[str, Any]], tuple[dict[str, Any], list[str], Mapping[str, Any]]
        ],
        event_type: str,
    ) -> Mapping[str, Any]:
        selector = _selector(payload)
        project_key = _project_key(selector)
        command_id = _opaque(payload.get("command_id"), "command_id")
        idempotency_key = _text(
            payload.get("idempotency_key"), "idempotency_key", maximum=256
        )
        request_sha256 = _hash(
            {key: value for key, value in payload.items() if key != "idempotency_key"}
        )
        idempotency_sha256 = hashlib.sha256(idempotency_key.encode("utf-8")).hexdigest()

        with self._lock:
            with self._connection() as connection:
                connection.execute("BEGIN IMMEDIATE")
                row = self._reserve(
                    connection,
                    command_id=command_id,
                    request_sha256=request_sha256,
                    idempotency_sha256=idempotency_sha256,
                    owner_id=owner_id,
                    capability_id=capability_id,
                    project_key=project_key,
                )
                connection.execute("COMMIT")
            if row is not None:
                if row["state"] == "completed":
                    self._log(
                        "vme.command.replayed",
                        outcome="completed",
                        command_id=command_id,
                        project_key=project_key,
                        details={"request_sha256": request_sha256},
                    )
                    return json.loads(bytes(row["receipt_json"]).decode("utf-8"))
                if row["state"] == "rejected":
                    raise self._command_row_error(row)

            try:
                with self._connection() as connection:
                    connection.execute("BEGIN IMMEDIATE")
                    row = connection.execute(
                        "SELECT * FROM vme_commands WHERE command_id=?", (command_id,)
                    ).fetchone()
                    if row is None:
                        raise RuntimeError("accepted VME command row is missing")
                    if row["state"] == "completed":
                        connection.execute("COMMIT")
                        return json.loads(bytes(row["receipt_json"]).decode("utf-8"))
                    current = self._load(selector)
                    marker = current["project"].get("agent_rocko_authority")
                    if (
                        isinstance(marker, Mapping)
                        and marker.get("command_id") == command_id
                        and marker.get("request_sha256") == request_sha256
                    ):
                        generation, last_sequence = self._stream(
                            connection, project_key
                        )
                        sequence = int(marker.get("event_sequence", last_sequence + 1))
                        receipt = {
                            **dict(marker["receipt"]),
                            "change_token": current["change_token"],
                            "recovered_after_interruption": True,
                        }
                        event = dict(marker["event"])
                        self._complete(
                            connection,
                            command_id=command_id,
                            project_key=project_key,
                            receipt=receipt,
                            event=event,
                            sequence=sequence,
                            generation=generation,
                        )
                        connection.execute("COMMIT")
                        self._add_references(
                            project_key, {}, _artifact_ids(current["project"])
                        )
                        self._log(
                            "vme.command.recovered",
                            outcome="completed",
                            command_id=command_id,
                            project_key=project_key,
                            details={
                                "sequence": sequence,
                                "request_sha256": request_sha256,
                            },
                            durable=True,
                        )
                        return receipt

                    self._expected(payload, current)
                    before = _artifact_ids(current["project"])
                    proposed, affected_ids, inverse = transform(
                        copy.deepcopy(current["project"])
                    )
                    after = _artifact_ids(proposed)
                    generation, last_sequence = self._stream(connection, project_key)
                    sequence = last_sequence + 1
                    projected_revision = (
                        0
                        if selector["kind"] == "current"
                        else int(current["revision"]) + 1
                    )
                    event = {
                        "schema_version": VME_TIMELINE_COMMAND_SCHEMA_VERSION,
                        "sequence": sequence,
                        "generation": generation,
                        "event_type": event_type,
                        "command_id": command_id,
                        "project": dict(selector),
                        "project_revision": projected_revision,
                        "affected_entity_ids": affected_ids,
                        "inverse": _clone(inverse),
                        "occurred_at_ns": max(time.time_ns(), 1),
                    }
                    marker_receipt = {
                        "command_id": command_id,
                        "project": dict(selector),
                        "revision": projected_revision,
                        "generation": generation,
                        "event_sequence": sequence,
                        "affected_entity_ids": affected_ids,
                        "inverse": _clone(inverse),
                        "replayed": False,
                    }
                    proposed["agent_rocko_authority"] = {
                        "command_id": command_id,
                        "request_sha256": request_sha256,
                        "event_sequence": sequence,
                        "receipt": marker_receipt,
                        "event": event,
                    }
                    added_references = self._add_references(project_key, before, after)
                    try:
                        saved = self._save(selector, proposed, current)
                    except Exception as primary_error:
                        marker_state = self._project_marker_state(
                            selector,
                            command_id=command_id,
                            request_sha256=request_sha256,
                        )
                        if marker_state is False:
                            self._rollback_added_references(
                                added_references, primary_error=primary_error
                            )
                        elif marker_state is None:
                            self._record_marker_uncertainty(
                                primary_error,
                                command_id=command_id,
                                project_key=project_key,
                                action="save",
                            )
                        raise
                    receipt = {**marker_receipt, "change_token": saved["change_token"]}
                    self._complete(
                        connection,
                        command_id=command_id,
                        project_key=project_key,
                        receipt=receipt,
                        event=event,
                        sequence=sequence,
                        generation=generation,
                    )
                    connection.execute("COMMIT")
                    self._remove_references(project_key, before, after)
                self._log(
                    "vme.command.completed",
                    outcome="completed",
                    command_id=command_id,
                    project_key=project_key,
                    details={
                        "request_sha256": request_sha256,
                        "event_type": event_type,
                        "sequence": sequence,
                        "affected_entity_count": len(affected_ids),
                    },
                    durable=True,
                )
                return receipt
            except ApplicationServiceError as exc:
                self._reject(command_id, exc)
                raise
            except VmeProjectConflictError as exc:
                error = ApplicationServiceError(
                    "vme.project_conflict", str(exc), status=409
                )
                self._reject(command_id, error)
                raise error from None
            except FileNotFoundError:
                error = ApplicationServiceError(
                    "vme.project_not_found", "VME project was not found", status=404
                )
                self._reject(command_id, error)
                raise error from None
            except (ProductArtifactError, ProductArtifactConflict, KeyError) as exc:
                error = ApplicationServiceError(
                    "vme.artifact_conflict",
                    "VME artifact verification failed",
                    status=409,
                )
                self._reject(command_id, error)
                raise error from exc
            except (TypeError, ValueError) as exc:
                error = ApplicationServiceError(
                    "vme.invalid_request", str(exc), status=400
                )
                self._reject(command_id, error)
                raise error from None

    def create_named(
        self,
        *,
        owner_id: str,
        payload: Mapping[str, Any],
    ) -> Mapping[str, Any]:
        selector = _selector(payload)
        if selector["kind"] != "named":
            raise ApplicationServiceError(
                "vme.invalid_request", "create requires a named project"
            )
        project_key = _project_key(selector)
        command_id = _opaque(payload.get("command_id"), "command_id")
        idempotency_key = _text(
            payload.get("idempotency_key"), "idempotency_key", maximum=256
        )
        document = payload.get("document", empty_vme_project())
        if not isinstance(document, Mapping):
            raise ApplicationServiceError(
                "vme.invalid_request", "document must be an object"
            )
        request_sha256 = _hash(
            {key: value for key, value in payload.items() if key != "idempotency_key"}
        )
        idempotency_sha256 = hashlib.sha256(idempotency_key.encode("utf-8")).hexdigest()
        with self._lock:
            with self._connection() as connection:
                connection.execute("BEGIN IMMEDIATE")
                row = self._reserve(
                    connection,
                    command_id=command_id,
                    request_sha256=request_sha256,
                    idempotency_sha256=idempotency_sha256,
                    owner_id=owner_id,
                    capability_id="vme.projects",
                    project_key=project_key,
                )
                if row is not None and row["state"] == "completed":
                    connection.execute("COMMIT")
                    return json.loads(bytes(row["receipt_json"]).decode("utf-8"))
                if row is not None and row["state"] == "rejected":
                    connection.execute("COMMIT")
                    raise self._command_row_error(row)
                try:
                    existing = self._load(selector)
                except FileNotFoundError:
                    existing = None
                if existing is not None:
                    marker = existing["project"].get("agent_rocko_authority")
                    if not (
                        isinstance(marker, Mapping)
                        and marker.get("command_id") == command_id
                        and marker.get("request_sha256") == request_sha256
                    ):
                        connection.execute("ROLLBACK")
                        error = ApplicationServiceError(
                            "vme.project_conflict", "project already exists", status=409
                        )
                        self._reject(command_id, error)
                        raise error
                    generation, _last = self._stream(connection, project_key)
                    sequence = int(marker["event_sequence"])
                    receipt = {
                        **dict(marker["receipt"]),
                        "change_token": existing["change_token"],
                        "recovered_after_interruption": True,
                    }
                    self._complete(
                        connection,
                        command_id=command_id,
                        project_key=project_key,
                        receipt=receipt,
                        event=dict(marker["event"]),
                        sequence=sequence,
                        generation=generation,
                    )
                    connection.execute("COMMIT")
                    self._add_references(
                        project_key, {}, _artifact_ids(existing["project"])
                    )
                    return receipt

                proposed = _clone(document)
                proposed.setdefault("schema", VME_PROJECT_SCHEMA)
                proposed.setdefault("version", VME_PROJECT_VERSION)
                before: dict[str, str] = {}
                after = _artifact_ids(proposed)
                added_references = self._add_references(project_key, before, after)
                generation, last_sequence = self._stream(connection, project_key)
                sequence = last_sequence + 1
                event = {
                    "schema_version": VME_TIMELINE_COMMAND_SCHEMA_VERSION,
                    "sequence": sequence,
                    "generation": generation,
                    "event_type": "vme.project.created",
                    "command_id": command_id,
                    "project": dict(selector),
                    "project_revision": 1,
                    "affected_entity_ids": ["project"],
                    "inverse": {"type": "delete_project", "expected_revision": 1},
                    "occurred_at_ns": max(time.time_ns(), 1),
                }
                marker_receipt = {
                    "command_id": command_id,
                    "project": dict(selector),
                    "revision": 1,
                    "generation": generation,
                    "event_sequence": sequence,
                    "affected_entity_ids": ["project"],
                    "inverse": event["inverse"],
                    "replayed": False,
                }
                proposed["agent_rocko_authority"] = {
                    "command_id": command_id,
                    "request_sha256": request_sha256,
                    "event_sequence": sequence,
                    "receipt": marker_receipt,
                    "event": event,
                }
                try:
                    saved = self.projects.save_named(
                        proposed, name=selector["name"], expected_revision=0
                    )
                except Exception as primary_error:
                    marker_state = self._project_marker_state(
                        selector,
                        command_id=command_id,
                        request_sha256=request_sha256,
                    )
                    if marker_state is False:
                        self._rollback_added_references(
                            added_references, primary_error=primary_error
                        )
                    elif marker_state is None:
                        self._record_marker_uncertainty(
                            primary_error,
                            command_id=command_id,
                            project_key=project_key,
                            action="creation",
                        )
                    raise
                receipt = {**marker_receipt, "change_token": saved["change_token"]}
                self._complete(
                    connection,
                    command_id=command_id,
                    project_key=project_key,
                    receipt=receipt,
                    event=event,
                    sequence=sequence,
                    generation=generation,
                )
                connection.execute("COMMIT")
            self._log(
                "vme.project.created",
                outcome="completed",
                command_id=command_id,
                project_key=project_key,
                details={"request_sha256": request_sha256, "sequence": sequence},
                durable=True,
            )
            return receipt

    def quarantine_unreadable(self, *, owner_id: str, payload: Mapping[str, Any]) -> Mapping[str, Any]:
        selector = _selector(payload)
        if selector["kind"] != "named":
            raise ApplicationServiceError("vme.invalid_request", "only named projects can be quarantined")
        if payload.get("confirm") is not True:
            raise ApplicationServiceError("vme.confirmation_required", "project quarantine requires confirm=true", status=409)
        token = _text(payload.get("expected_change_token"), "expected_change_token", maximum=128)
        command_id = _opaque(payload.get("command_id"), "command_id")
        idempotency = _text(payload.get("idempotency_key"), "idempotency_key", maximum=256)
        project_key = _project_key(selector)
        request_sha256 = _hash({k: v for k, v in payload.items() if k != "idempotency_key"})
        quarantine_id = _hash({"command_id": command_id, "owner_id": owner_id, "request": request_sha256})
        with self._lock:
            with self._connection() as connection:
                connection.execute("BEGIN IMMEDIATE")
                row = self._reserve(connection, command_id=command_id, request_sha256=request_sha256,
                                    idempotency_sha256=hashlib.sha256(idempotency.encode("utf-8")).hexdigest(),
                                    owner_id=owner_id, capability_id="vme.projects", project_key=project_key)
                if row is not None and row["state"] == "completed":
                    connection.execute("COMMIT")
                    return json.loads(bytes(row["receipt_json"]).decode("utf-8"))
                if row is not None and row["state"] == "rejected":
                    raise self._command_row_error(row)
                # Preserve the exact retry identity before moving any files.
                connection.execute("COMMIT")
                connection.execute("BEGIN IMMEDIATE")
                result = self.projects.quarantine_unreadable(
                    name=selector["name"], expected_change_token=token,
                    quarantine_id=quarantine_id, confirmed=True,
                )
                generation, previous = self._stream(connection, project_key)
                sequence = previous + 1
                event = {"schema_version": VME_TIMELINE_COMMAND_SCHEMA_VERSION,
                         "sequence": sequence, "generation": generation,
                         "event_type": "vme.project.quarantined", "command_id": command_id,
                         "project": dict(selector), "project_revision": 0,
                         "affected_entity_ids": ["project"],
                         "inverse": {"type": "restore_quarantined_project", "available": False,
                                     "quarantine_id": quarantine_id},
                         "occurred_at_ns": max(time.time_ns(), 1)}
                receipt = {"command_id": command_id, "project": dict(selector), **result,
                           "generation": generation, "event_sequence": sequence,
                           "preserved": True}
                self._complete(connection, command_id=command_id, project_key=project_key,
                               receipt=receipt, event=event, sequence=sequence, generation=generation)
                connection.execute("COMMIT")
            # Artifact references deliberately remain retained for the damaged document.
            return receipt

    def delete_named(
        self,
        *,
        owner_id: str,
        payload: Mapping[str, Any],
    ) -> Mapping[str, Any]:
        selector = _selector(payload)
        if selector["kind"] != "named":
            raise ApplicationServiceError(
                "vme.invalid_request", "only named projects can be deleted"
            )
        project_key = _project_key(selector)
        command_id = _opaque(payload.get("command_id"), "command_id")
        idempotency_key = _text(
            payload.get("idempotency_key"), "idempotency_key", maximum=256
        )
        expected_revision = _integer(
            payload.get("expected_revision"),
            "expected_revision",
            minimum=1,
            maximum=2**63 - 1,
        )
        if payload.get("confirm") is not True:
            raise ApplicationServiceError(
                "vme.confirmation_required",
                "project deletion requires confirm=true",
                status=409,
            )
        request_sha256 = _hash(
            {key: value for key, value in payload.items() if key != "idempotency_key"}
        )
        idempotency_sha256 = hashlib.sha256(idempotency_key.encode("utf-8")).hexdigest()
        with self._lock:
            with self._connection() as connection:
                connection.execute("BEGIN IMMEDIATE")
                try:
                    initial = self._load(selector)
                except FileNotFoundError:
                    initial = None
                existing_row = connection.execute(
                    "SELECT * FROM vme_commands WHERE command_id=?", (command_id,)
                ).fetchone()
                if initial is None and existing_row is None:
                    connection.execute("ROLLBACK")
                    raise ApplicationServiceError(
                        "vme.project_not_found", "VME project was not found", status=404
                    )
                if (
                    initial is not None
                    and int(initial["revision"]) != expected_revision
                ):
                    connection.execute("ROLLBACK")
                    raise ApplicationServiceError(
                        "vme.project_conflict",
                        "named project changed before deletion",
                        status=409,
                    )
                row = self._reserve(
                    connection,
                    command_id=command_id,
                    request_sha256=request_sha256,
                    idempotency_sha256=idempotency_sha256,
                    owner_id=owner_id,
                    capability_id="vme.projects",
                    project_key=project_key,
                )
                if row is not None and row["state"] == "completed":
                    connection.execute("COMMIT")
                    return json.loads(bytes(row["receipt_json"]).decode("utf-8"))
                if row is not None and row["state"] == "rejected":
                    connection.execute("COMMIT")
                    raise self._command_row_error(row)
                if row is None:
                    # Persist the deletion fence before removing the directory.
                    # A restart can then distinguish a completed deletion from a
                    # project that never existed.
                    connection.execute("COMMIT")
                    connection.execute("BEGIN IMMEDIATE")
                    row = connection.execute(
                        "SELECT * FROM vme_commands WHERE command_id=?", (command_id,)
                    ).fetchone()
                    if row is None:
                        raise RuntimeError(
                            "accepted VME deletion command row is missing"
                        )
                try:
                    current = self._load(selector)
                except FileNotFoundError:
                    before = {}
                else:
                    if int(current["revision"]) != expected_revision:
                        connection.execute("ROLLBACK")
                        error = ApplicationServiceError(
                            "vme.project_conflict",
                            "named project changed before deletion",
                            status=409,
                        )
                        self._reject(command_id, error)
                        raise error
                    before = _artifact_ids(current["project"])
                    self.projects.delete_named(
                        name=selector["name"],
                        expected_revision=expected_revision,
                        confirmed=True,
                    )
                generation, last_sequence = self._stream(connection, project_key)
                sequence = last_sequence + 1
                event = {
                    "schema_version": VME_TIMELINE_COMMAND_SCHEMA_VERSION,
                    "sequence": sequence,
                    "generation": generation,
                    "event_type": "vme.project.deleted",
                    "command_id": command_id,
                    "project": dict(selector),
                    "project_revision": expected_revision,
                    "affected_entity_ids": ["project"],
                    "inverse": {"type": "restore_from_backup", "available": False},
                    "occurred_at_ns": max(time.time_ns(), 1),
                }
                receipt = {
                    "command_id": command_id,
                    "project": dict(selector),
                    "revision": expected_revision,
                    "deleted": True,
                    "generation": generation,
                    "event_sequence": sequence,
                    "affected_entity_ids": ["project"],
                    "inverse": event["inverse"],
                    "replayed": False,
                }
                self._complete(
                    connection,
                    command_id=command_id,
                    project_key=project_key,
                    receipt=receipt,
                    event=event,
                    sequence=sequence,
                    generation=generation,
                )
                connection.execute("COMMIT")
            self._remove_references(project_key, before, {})
            self._log(
                "vme.project.deleted",
                outcome="completed",
                command_id=command_id,
                project_key=project_key,
                details={"request_sha256": request_sha256, "sequence": sequence},
                durable=True,
            )
            return receipt

    def preview(
        self,
        *,
        payload: Mapping[str, Any],
        transform: Callable[
            [dict[str, Any]], tuple[dict[str, Any], list[str], Mapping[str, Any]]
        ],
    ) -> Mapping[str, Any]:
        selector = _selector(payload)
        current = self._load(selector)
        self._expected(payload, current)
        proposed, affected, inverse = transform(copy.deepcopy(current["project"]))
        before = _artifact_ids(current["project"])
        after = _artifact_ids(proposed)
        for artifact_id in after.values():
            self.artifacts.verify(artifact_id)
        return {
            "dry_run": True,
            "project": dict(selector),
            "base_revision": current["revision"],
            "base_change_token": current["change_token"],
            "project_sha256": _hash(proposed),
            "affected_entity_ids": affected,
            "inverse": _clone(inverse),
            "artifact_references_added": len(set(after.items()) - set(before.items())),
            "artifact_references_removed": len(
                set(before.items()) - set(after.items())
            ),
        }

    def events(
        self,
        selector: Mapping[str, str],
        *,
        after_cursor: int,
        limit: int,
        generation: str | None,
    ) -> Mapping[str, Any]:
        project_key = _project_key(selector)
        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            current_generation, last_sequence = self._stream(connection, project_key)
            if generation is not None and generation != current_generation:
                connection.execute("COMMIT")
                current = self._load(selector)
                return {
                    "generation": current_generation,
                    "next_cursor": last_sequence,
                    "has_more": False,
                    "events": [],
                    "replacement_snapshot": {
                        "project": dict(selector),
                        "revision": current["revision"],
                        "change_token": current["change_token"],
                    },
                }
            rows = connection.execute(
                "SELECT sequence,event_json FROM vme_events WHERE project_key=? AND sequence>? "
                "ORDER BY sequence LIMIT ?",
                (project_key, after_cursor, limit + 1),
            ).fetchall()
            connection.execute("COMMIT")
        has_more = len(rows) > limit
        accepted = rows[:limit]
        events = [
            json.loads(bytes(row["event_json"]).decode("utf-8")) for row in accepted
        ]
        next_cursor = after_cursor if not accepted else int(accepted[-1]["sequence"])
        return {
            "generation": current_generation,
            "next_cursor": next_cursor,
            "has_more": has_more,
            "events": events,
            "replacement_snapshot": None,
        }


def _find(items: list[Any], field: str, value: Any) -> tuple[int, Mapping[str, Any]]:
    for index, item in enumerate(items):
        if isinstance(item, Mapping) and item.get(field) == value:
            return index, item
    raise ApplicationServiceError(
        "vme.entity_not_found", "VME entity was not found", status=404
    )


def _timeline_transform(
    command: Mapping[str, Any],
    artifacts: ProductArtifactStore,
    *,
    preverified_manifest: ProductArtifactManifest | None = None,
) -> Callable[[dict[str, Any]], tuple[dict[str, Any], list[str], Mapping[str, Any]]]:
    command_type = command.get("type")
    if command_type not in _COMMAND_TYPES:
        raise ApplicationServiceError(
            "vme.command_unsupported", "VME timeline command is unsupported"
        )

    def apply(
        project: dict[str, Any],
    ) -> tuple[dict[str, Any], list[str], Mapping[str, Any]]:
        timeline = project["timeline"]
        clips = timeline["clips"]
        tracks = timeline["tracks"]
        transitions = timeline["transitions"]
        media_bin = project["media_bin"]

        if command_type == "register_artifact":
            _fields(command, {"type", "artifact_id", "media_id", "display_name"})
            artifact_id = _text(
                command.get("artifact_id"), "command.artifact_id", maximum=71
            )
            if _ARTIFACT_ID.fullmatch(artifact_id) is None:
                raise ApplicationServiceError(
                    "vme.invalid_request", "artifact_id is invalid"
                )
            if preverified_manifest is None:
                manifest = artifacts.verify(artifact_id)
            elif preverified_manifest.artifact_id == artifact_id:
                manifest = preverified_manifest
            else:
                raise ApplicationServiceError(
                    "vme.artifact_conflict",
                    "Preverified artifact identity differs from the registration",
                    status=409,
                )
            media_id = command.get("media_id") or "media-" + manifest.sha256[:20]
            media_id = _entity(media_id, "command.media_id")
            display = command.get("display_name")
            if display is not None:
                display = _text(display, "command.display_name")
            try:
                _index, existing = _find(media_bin, "media_id", media_id)
            except ApplicationServiceError:
                media_bin.append(_public_media(manifest, media_id, display))
                return (
                    project,
                    [media_id, artifact_id],
                    {"type": "remove_media", "media_id": media_id},
                )
            if existing.get("artifact_id") != artifact_id:
                raise ApplicationServiceError(
                    "vme.media_conflict",
                    "media_id belongs to another artifact",
                    status=409,
                )
            return (
                project,
                [media_id, artifact_id],
                {"type": "compound", "commands": []},
            )

        if command_type == "remove_media":
            _fields(command, {"type", "media_id", "cascade"})
            media_id = _entity(command.get("media_id"), "command.media_id")
            index, item = _find(media_bin, "media_id", media_id)
            dependent = [
                dict(clip) for clip in clips if clip.get("media_id") == media_id
            ]
            if dependent and command.get("cascade") is not True:
                raise ApplicationServiceError(
                    "vme.media_in_use", "media is used by timeline clips", status=409
                )
            dependent_ids = {str(clip["id"]) for clip in dependent}
            dependent_transitions = [
                dict(item)
                for item in transitions
                if item.get("from_clip_id") in dependent_ids
                or item.get("to_clip_id") in dependent_ids
            ]
            clip_positions = {clip["id"]: i for i, clip in enumerate(clips)}
            clips[:] = [clip for clip in clips if clip.get("media_id") != media_id]
            timeline["transitions"] = [
                item for item in transitions if item not in dependent_transitions
            ]
            dependent_pairs = [
                dict(item)
                for item in timeline["transition_pairs"]
                if item.get("from_clip_id") in dependent_ids
                or item.get("to_clip_id") in dependent_ids
            ]
            timeline["transition_pairs"] = [
                item
                for item in timeline["transition_pairs"]
                if item not in dependent_pairs
            ]
            media_bin.pop(index)
            inverse_commands: list[Mapping[str, Any]] = [
                {
                    "type": "register_artifact",
                    "artifact_id": item["artifact_id"],
                    "media_id": media_id,
                    **(
                        {"display_name": item["display_name"]}
                        if item.get("display_name")
                        else {}
                    ),
                }
            ]
            inverse_commands.extend(
                {"type": "add_clip", "clip": clip, "index": clip_positions[clip["id"]]} for clip in dependent
            )
            inverse_commands.extend(
                {"type": "add_transition", "transition": item}
                for item in dependent_transitions
            )
            inverse_commands.extend(
                {
                    "type": "add_transition",
                    "collection": "transition_pairs",
                    "transition": item,
                }
                for item in dependent_pairs
            )
            return (
                project,
                [media_id, *[str(clip["id"]) for clip in dependent]],
                {
                    "type": "compound",
                    "commands": inverse_commands,
                },
            )

        if command_type == "insert_artifact_clip":
            _fields(
                command, {"type", "artifact_id", "media_id", "display_name", "clip"}
            )
            registration = {
                "type": "register_artifact",
                "artifact_id": command.get("artifact_id"),
                **(
                    {"media_id": command["media_id"]}
                    if command.get("media_id") is not None
                    else {}
                ),
                **(
                    {"display_name": command["display_name"]}
                    if command.get("display_name") is not None
                    else {}
                ),
            }
            project, registration_ids, registration_inverse = _timeline_transform(
                registration, artifacts
            )(project)
            media_id = str(registration_ids[0])
            clip = _clone(command.get("clip"))
            if not isinstance(clip, dict):
                raise ApplicationServiceError(
                    "vme.invalid_request", "command.clip must be an object"
                )
            clip["media_id"] = media_id
            project, clip_ids, _clip_inverse = _timeline_transform(
                {"type": "add_clip", "clip": clip}, artifacts
            )(project)
            return (
                project,
                [*registration_ids, *clip_ids],
                {
                    "type": "compound",
                    "commands": [
                        {"type": "remove_clip", "clip_id": clip_ids[0]},
                        *([registration_inverse]
                          if registration_inverse.get("type") == "remove_media" else []),
                    ],
                },
            )

        if command_type == "add_track":
            _fields(command, {"type", "track"})
            track = _clone(command.get("track"))
            if not isinstance(track, dict):
                raise ApplicationServiceError(
                    "vme.invalid_request", "command.track must be an object"
                )
            track_id = _integer(
                track.get("track"), "command.track.track", minimum=0, maximum=200
            )
            try:
                _find(tracks, "track", track_id)
            except ApplicationServiceError:
                tracks.append(track)
                tracks.sort(key=lambda item: int(item["track"]))
                return (
                    project,
                    [f"track:{track_id}"],
                    {"type": "remove_track", "track": track_id},
                )
            raise ApplicationServiceError(
                "vme.track_conflict", "track already exists", status=409
            )

        if command_type in {"update_track", "remove_track"}:
            allowed = (
                {"type", "track", "patch"}
                if command_type == "update_track"
                else {"type", "track", "cascade"}
            )
            _fields(command, allowed)
            track_id = _integer(
                command.get("track"), "command.track", minimum=0, maximum=200
            )
            index, previous = _find(tracks, "track", track_id)
            if command_type == "update_track":
                patch = command.get("patch")
                if (
                    not isinstance(patch, Mapping)
                    or "track" in patch
                    or "type" in patch
                ):
                    raise ApplicationServiceError(
                        "vme.invalid_request",
                        "track patch cannot change identity or type",
                    )
                merged = {**dict(previous), **_clone(patch)}
                # null unsets a field, so an inverse restores an absent setting exactly.
                for key, value in patch.items():
                    if value is None:
                        merged.pop(key, None)
                tracks[index] = merged
                return (
                    project,
                    [f"track:{track_id}"],
                    {
                        "type": "update_track",
                        "track": track_id,
                        "patch": {key: previous.get(key) for key in patch},
                    },
                )
            dependent = [dict(clip) for clip in clips if clip.get("track") == track_id]
            if dependent and command.get("cascade") is not True:
                raise ApplicationServiceError(
                    "vme.track_in_use", "track contains timeline clips", status=409
                )
            dependent_ids = {str(clip["id"]) for clip in dependent}
            dependent_transitions = [
                dict(item)
                for item in transitions
                if item.get("from_clip_id") in dependent_ids
                or item.get("to_clip_id") in dependent_ids
            ]
            tracks.pop(index)
            clip_positions = {clip["id"]: i for i, clip in enumerate(clips)}
            clips[:] = [clip for clip in clips if clip.get("track") != track_id]
            timeline["transitions"] = [
                item for item in transitions if item not in dependent_transitions
            ]
            dependent_pairs = [
                dict(item)
                for item in timeline["transition_pairs"]
                if item.get("from_clip_id") in dependent_ids
                or item.get("to_clip_id") in dependent_ids
            ]
            timeline["transition_pairs"] = [
                item
                for item in timeline["transition_pairs"]
                if item not in dependent_pairs
            ]
            return (
                project,
                [f"track:{track_id}", *[str(item["id"]) for item in dependent]],
                {
                    "type": "compound",
                    "commands": [
                        {"type": "add_track", "track": dict(previous)},
                        *({"type": "add_clip", "clip": clip, "index": clip_positions[clip["id"]]} for clip in dependent),
                        *(
                            {"type": "add_transition", "transition": item}
                            for item in dependent_transitions
                        ),
                        *(
                            {
                                "type": "add_transition",
                                "collection": "transition_pairs",
                                "transition": item,
                            }
                            for item in dependent_pairs
                        ),
                    ],
                },
            )

        if command_type == "set_subtitle_clips":
            _fields(
                command,
                {"type", "track", "clips", "create_track", "positions"},
            )
            track_id = _integer(
                command.get("track"), "command.track", minimum=0, maximum=200
            )
            create_track = command.get("create_track", False)
            if not isinstance(create_track, bool):
                raise ApplicationServiceError(
                    "vme.invalid_request", "command.create_track must be boolean"
                )
            raw_replacements = command.get("clips")
            if (
                not isinstance(raw_replacements, (list, tuple))
                or len(raw_replacements) > MAX_VME_SUBTITLE_CUES
            ):
                raise ApplicationServiceError(
                    "vme.invalid_request",
                    f"command.clips must contain at most {MAX_VME_SUBTITLE_CUES} items",
                )
            replacements: list[dict[str, Any]] = []
            replacement_ids: set[str] = set()
            for replacement_index, raw in enumerate(raw_replacements):
                try:
                    replacement = normalize_subtitle_clip(
                        raw, track=track_id, index=replacement_index
                    )
                except VmeSubtitleError as exc:
                    raise ApplicationServiceError(
                        "vme.invalid_request", str(exc)
                    ) from None
                clip_id = _entity(
                    replacement.get("id"),
                    f"command.clips[{replacement_index}].id",
                )
                if clip_id in replacement_ids:
                    raise ApplicationServiceError(
                        "vme.clip_conflict",
                        "replacement subtitle clip ids must be unique",
                        status=409,
                    )
                replacement["id"] = clip_id
                replacement_ids.add(clip_id)
                replacements.append(replacement)

            track_index = next(
                (
                    index
                    for index, item in enumerate(tracks)
                    if isinstance(item, Mapping) and item.get("track") == track_id
                ),
                None,
            )
            created_track = track_index is None
            if created_track:
                if not create_track:
                    raise ApplicationServiceError(
                        "vme.entity_not_found",
                        "subtitle track was not found",
                        status=404,
                    )
                if len(tracks) >= MAX_VME_TRACKS:
                    raise ApplicationServiceError(
                        "vme.track_limit_exceeded",
                        "VME project track inventory is full",
                        status=409,
                    )
                tracks.append({"track": track_id, "type": "text", "name": "Subtitles"})
                tracks.sort(key=lambda item: int(item["track"]))
            elif tracks[track_index].get("type") != "text":
                raise ApplicationServiceError(
                    "vme.track_conflict",
                    "subtitle target track is not a text track",
                    status=409,
                )

            previous_positions = [
                index
                for index, clip in enumerate(clips)
                if clip.get("track") == track_id and clip.get("source") == "subtitle"
            ]
            previous = [dict(clips[index]) for index in previous_positions]
            retained = [
                clip
                for clip in clips
                if not (
                    clip.get("track") == track_id and clip.get("source") == "subtitle"
                )
            ]
            retained_ids = {
                str(clip.get("id"))
                for clip in retained
                if isinstance(clip, Mapping) and clip.get("id") is not None
            }
            collision = sorted(retained_ids & replacement_ids)
            if collision:
                raise ApplicationServiceError(
                    "vme.clip_conflict",
                    "replacement subtitle clip id conflicts with another timeline clip",
                    status=409,
                )
            if len(retained) + len(replacements) > MAX_VME_CLIPS:
                raise ApplicationServiceError(
                    "vme.clip_limit_exceeded",
                    "VME project clip inventory is full",
                    status=409,
                )
            raw_positions = command.get("positions")
            if raw_positions is None:
                replacement_positions = list(
                    range(len(retained), len(retained) + len(replacements))
                )
            else:
                if not isinstance(raw_positions, (list, tuple)) or len(raw_positions) != len(
                    replacements
                ):
                    raise ApplicationServiceError(
                        "vme.invalid_request",
                        "command.positions must match command.clips",
                    )
                replacement_positions = []
                final_length = len(retained) + len(replacements)
                for position_index, position in enumerate(raw_positions):
                    if (
                        isinstance(position, bool)
                        or not isinstance(position, int)
                        or not 0 <= position < final_length
                        or (
                            replacement_positions
                            and position <= replacement_positions[-1]
                        )
                    ):
                        raise ApplicationServiceError(
                            "vme.invalid_request",
                            f"command.positions[{position_index}] is invalid",
                        )
                    replacement_positions.append(position)
            replacement_by_position = dict(
                zip(replacement_positions, replacements, strict=True)
            )
            retained_iterator = iter(retained)
            placed: list[dict[str, Any]] = []
            for index in range(len(retained) + len(replacements)):
                replacement = replacement_by_position.get(index)
                if replacement is not None:
                    placed.append(replacement)
                    continue
                try:
                    placed.append(next(retained_iterator))
                except StopIteration as exc:  # pragma: no cover - guarded arithmetic
                    raise AssertionError(
                        "subtitle placement did not consume retained clips"
                    ) from exc
            clips[:] = placed
            inverse: Mapping[str, Any] = {
                "type": "set_subtitle_clips",
                "track": track_id,
                "clips": previous,
                "create_track": False,
                "positions": previous_positions,
            }
            if created_track:
                inverse = {
                    "type": "compound",
                    "commands": [
                        inverse,
                        {"type": "remove_track", "track": track_id},
                    ],
                }
            affected_ids = list(
                dict.fromkeys(
                    [
                        *(str(item["id"]) for item in previous),
                        *(str(item["id"]) for item in replacements),
                        *([f"track:{track_id}"] if created_track else []),
                    ]
                )
            )
            return project, affected_ids, inverse

        if command_type == "add_clip":
            _fields(command, {"type", "clip", "index"})
            clip = _clone(command.get("clip"))
            if not isinstance(clip, dict):
                raise ApplicationServiceError(
                    "vme.invalid_request", "command.clip must be an object"
                )
            clip_id = _entity(clip.get("id"), "command.clip.id")
            try:
                _find(clips, "id", clip_id)
            except ApplicationServiceError:
                position = _integer(
                    command.get("index", len(clips)), "command.index",
                    minimum=0, maximum=len(clips),
                )
                clips.insert(position, clip)
                return project, [clip_id], {"type": "remove_clip", "clip_id": clip_id}
            raise ApplicationServiceError(
                "vme.clip_conflict", "clip already exists", status=409
            )

        if command_type in {
            "update_clip",
            "move_clip",
            "resolve_placeholder",
            "remove_clip",
        }:
            clip_id = _entity(command.get("clip_id"), "command.clip_id")
            index, previous = _find(clips, "id", clip_id)
            if command_type == "remove_clip":
                _fields(command, {"type", "clip_id"})
                clips.pop(index)
                dependent_transitions = [
                    dict(item)
                    for item in transitions
                    if item.get("from_clip_id") != clip_id
                    and item.get("to_clip_id") != clip_id
                ]
                removed_transitions = [
                    dict(item)
                    for item in transitions
                    if item not in dependent_transitions
                ]
                timeline["transitions"] = dependent_transitions
                retained_pairs = [
                    dict(item)
                    for item in timeline["transition_pairs"]
                    if item.get("from_clip_id") != clip_id
                    and item.get("to_clip_id") != clip_id
                ]
                removed_pairs = [
                    dict(item)
                    for item in timeline["transition_pairs"]
                    if item not in retained_pairs
                ]
                timeline["transition_pairs"] = retained_pairs
                return (
                    project,
                    [clip_id],
                    {
                        "type": "compound",
                        "commands": [
                            {"type": "add_clip", "clip": dict(previous), "index": index},
                            *(
                                {"type": "add_transition", "transition": item}
                                for item in removed_transitions
                            ),
                            *(
                                {
                                    "type": "add_transition",
                                    "collection": "transition_pairs",
                                    "transition": item,
                                }
                                for item in removed_pairs
                            ),
                        ],
                    },
                )
            remove_fields: list[str] = []
            if command_type == "move_clip":
                _fields(command, {"type", "clip_id", "timeline_start", "track"})
                patch = {}
                if "timeline_start" in command:
                    if command["timeline_start"] is None:
                        raise ApplicationServiceError(
                            "vme.invalid_request",
                            "command.timeline_start cannot be null",
                        )
                    patch["timeline_start"] = command["timeline_start"]
                if "track" in command:
                    if command["track"] is None:
                        raise ApplicationServiceError(
                            "vme.invalid_request",
                            "command.track cannot be null",
                        )
                    patch["track"] = command["track"]
                if not patch:
                    raise ApplicationServiceError(
                        "vme.invalid_request",
                        "move_clip requires timeline_start or track",
                    )
            elif command_type == "resolve_placeholder":
                _fields(
                    command, {"type", "clip_id", "media_id", "duration", "out_time"}
                )
                media_id = _entity(command.get("media_id"), "command.media_id")
                placeholder = previous.get("placeholder")
                if (isinstance(placeholder, Mapping) and placeholder.get("needs_duration")
                        and "duration" not in command and "out_time" not in command):
                    raise ApplicationServiceError("vme.invalid_request", "This imported clip requires an explicit duration or out_time")
                patch = {"media_id": media_id, "placeholder": None}
                if "duration" in command:
                    patch["duration"] = command["duration"]
                if "out_time" in command:
                    patch["out_time"] = command["out_time"]
            else:
                _fields(command, {"type", "clip_id", "patch", "remove_fields"})
                patch = command.get("patch")
                if not isinstance(patch, Mapping) or set(patch) & {"id", "type"}:
                    raise ApplicationServiceError(
                        "vme.invalid_request", "clip patch cannot change id or type"
                    )
                remove_fields = command.get("remove_fields", [])
                if (
                    not isinstance(remove_fields, (list, tuple))
                    or any(not isinstance(key, str) for key in remove_fields)
                    or len(set(remove_fields)) != len(remove_fields)
                    or set(remove_fields) & ({"id", "type"} | set(patch))
                ):
                    raise ApplicationServiceError(
                        "vme.invalid_request",
                        "clip remove_fields must be unique strings, exclude id/type, "
                        "and not overlap the patch",
                    )
            updated = {**dict(previous), **_clone(patch)}
            for key in remove_fields:
                updated.pop(key, None)
            if updated.get("placeholder") is None:
                updated.pop("placeholder", None)
            clips[index] = updated
            touched_fields = [*patch, *remove_fields]
            inverse = {
                "type": "update_clip",
                "clip_id": clip_id,
                "patch": {key: previous[key] for key in touched_fields if key in previous},
            }
            newly_added_fields = [key for key in touched_fields if key not in previous]
            if newly_added_fields:
                # JSON null is a saved value, not a request to remove an absent field.
                inverse["remove_fields"] = newly_added_fields
            return (
                project,
                [clip_id],
                inverse,
            )

        if command_type in {"add_transition", "update_transition", "remove_transition"}:
            collection = command.get("collection", "transitions")
            if collection not in {"transitions", "transition_pairs"}:
                raise ApplicationServiceError(
                    "vme.invalid_request", "transition collection is unsupported"
                )
            transition_items = timeline[collection]
            if command_type == "add_transition":
                _fields(command, {"type", "collection", "transition"})
                transition = _clone(command.get("transition"))
                if not isinstance(transition, dict):
                    raise ApplicationServiceError(
                        "vme.invalid_request", "command.transition must be an object"
                    )
                if collection == "transition_pairs" and "id" not in transition:
                    from_id = _entity(
                        transition.get("from_clip_id"),
                        "command.transition.from_clip_id",
                    )
                    to_id = _entity(
                        transition.get("to_clip_id"),
                        "command.transition.to_clip_id",
                    )
                    if any(
                        row.get("from_clip_id") == from_id
                        and row.get("to_clip_id") == to_id
                        for row in transition_items
                    ):
                        raise ApplicationServiceError(
                            "vme.transition_conflict",
                            "transition pair already exists",
                            status=409,
                        )
                    transition_items.append(transition)
                    # Receipt identity only; never inject an ID into the saved pair.
                    pair_id = "transition-pair:" + hashlib.sha256(
                        (from_id + "\0" + to_id).encode()
                    ).hexdigest()[:32]
                    return (
                        project,
                        [pair_id],
                        {
                            "type": "remove_transition",
                            "collection": "transition_pairs",
                            "from_clip_id": from_id,
                            "to_clip_id": to_id,
                        },
                    )
                transition_id = _entity(transition.get("id"), "command.transition.id")
                try:
                    _find(transition_items, "id", transition_id)
                except ApplicationServiceError:
                    transition_items.append(transition)
                    return (
                        project,
                        [transition_id],
                        {
                            "type": "remove_transition",
                            "collection": collection,
                            "transition_id": transition_id,
                        },
                    )
                raise ApplicationServiceError(
                    "vme.transition_conflict", "transition already exists", status=409
                )
            if command_type == "update_transition" and (
                "from_clip_id" in command or "to_clip_id" in command
            ):
                _fields(command, {
                    "type", "collection", "from_clip_id", "to_clip_id", "patch", "remove_fields",
                })
                if collection != "transition_pairs":
                    raise ApplicationServiceError(
                        "vme.invalid_request", "endpoint selectors require transition_pairs"
                    )
                from_id = _entity(command.get("from_clip_id"), "command.from_clip_id")
                to_id = _entity(command.get("to_clip_id"), "command.to_clip_id")
                matches = [
                    (i, row) for i, row in enumerate(transition_items)
                    if row.get("from_clip_id") == from_id and row.get("to_clip_id") == to_id
                ]
                if len(matches) != 1:
                    raise ApplicationServiceError(
                        "vme.transition_conflict",
                        "transition endpoints must identify exactly one saved pair", status=409,
                    )
                index, previous = matches[0]
                patch = command.get("patch")
                removable = {"type", "duration"}
                allowed = removable | {"from_clip_id", "to_clip_id"}
                remove_fields = command.get("remove_fields", [])
                if (
                    not isinstance(patch, Mapping) or set(patch) - allowed
                    or not isinstance(remove_fields, list)
                    or any(not isinstance(key, str) or key not in removable for key in remove_fields)
                    or len(set(remove_fields)) != len(remove_fields)
                    or set(remove_fields) & set(patch)
                    or not (patch or remove_fields)
                ):
                    raise ApplicationServiceError(
                        "vme.invalid_request", "pair patch must update endpoints/type/duration; "
                        "remove_fields can remove only type/duration without overlapping the patch",
                    )
                updated = {**dict(previous), **_clone(patch)}
                for key in remove_fields:
                    updated.pop(key, None)
                updated_from = _entity(updated.get("from_clip_id"), "pair.from_clip_id")
                updated_to = _entity(updated.get("to_clip_id"), "pair.to_clip_id")
                if any(
                    i != index and row.get("from_clip_id") == updated_from
                    and row.get("to_clip_id") == updated_to
                    for i, row in enumerate(transition_items)
                ):
                    raise ApplicationServiceError(
                        "vme.transition_conflict", "updated endpoints already identify another pair", status=409
                    )
                transition_items[index] = updated
                touched = [*patch, *remove_fields]
                inverse = {
                    "type": "update_transition", "collection": "transition_pairs",
                    "from_clip_id": updated_from, "to_clip_id": updated_to,
                    "patch": {key: previous[key] for key in touched if key in previous},
                }
                added = [key for key in touched if key not in previous]
                if added:
                    inverse["remove_fields"] = added
                # Receipt identity only; never inject an ID into the saved pair.
                pair_id = "transition-pair:" + hashlib.sha256(
                    (from_id + "\0" + to_id).encode()
                ).hexdigest()[:32]
                return project, [pair_id], inverse
            if command_type == "remove_transition" and (
                "from_clip_id" in command or "to_clip_id" in command
            ):
                _fields(command, {"type", "collection", "from_clip_id", "to_clip_id"})
                if collection != "transition_pairs":
                    raise ApplicationServiceError(
                        "vme.invalid_request",
                        "endpoint selectors require transition_pairs",
                    )
                from_id = _entity(command.get("from_clip_id"), "command.from_clip_id")
                to_id = _entity(command.get("to_clip_id"), "command.to_clip_id")
                matches = [
                    (i, row)
                    for i, row in enumerate(transition_items)
                    if row.get("from_clip_id") == from_id
                    and row.get("to_clip_id") == to_id
                ]
                if len(matches) != 1:
                    raise ApplicationServiceError(
                        "vme.transition_conflict",
                        "transition endpoints must identify exactly one saved pair",
                        status=409,
                    )
                index, previous = matches[0]
                transition_items.pop(index)
                pair_id = "transition-pair:" + hashlib.sha256(
                    (from_id + "\0" + to_id).encode()
                ).hexdigest()[:32]
                return (
                    project,
                    [pair_id],
                    {
                        "type": "add_transition",
                        "collection": "transition_pairs",
                        "transition": dict(previous),
                    },
                )
            transition_id = _entity(
                command.get("transition_id"), "command.transition_id"
            )
            index, previous = _find(transition_items, "id", transition_id)
            if command_type == "remove_transition":
                _fields(command, {"type", "collection", "transition_id"})
                transition_items.pop(index)
                return (
                    project,
                    [transition_id],
                    {
                        "type": "add_transition",
                        "collection": collection,
                        "transition": dict(previous),
                    },
                )
            _fields(command, {"type", "collection", "transition_id", "patch", "remove_fields"})
            patch = command.get("patch")
            if not isinstance(patch, Mapping) or "id" in patch:
                raise ApplicationServiceError(
                    "vme.invalid_request", "transition patch cannot change id"
                )
            remove_fields = command.get("remove_fields", [])
            if (not isinstance(remove_fields, list)
                    or any(not isinstance(key, str) or key == "id" for key in remove_fields)
                    or len(set(remove_fields)) != len(remove_fields)
                    or set(remove_fields) & set(patch)):
                raise ApplicationServiceError("vme.invalid_request",
                    "transition remove_fields must be unique strings, exclude id, and not overlap patch")
            updated = {**dict(previous), **_clone(patch)}
            for key in remove_fields:
                updated.pop(key, None)
            transition_items[index] = updated
            touched = [*patch, *remove_fields]
            inverse = {
                "type": "update_transition", "collection": collection,
                "transition_id": transition_id,
                "patch": {key: previous[key] for key in touched if key in previous},
            }
            added = [key for key in patch if key not in previous]
            if added:
                inverse["remove_fields"] = added
            return (
                project,
                [transition_id],
                inverse,
            )

        if command_type == "replace_timeline":
            _fields(command, {"type", "timeline"})
            replacement = _clone(command.get("timeline"))
            if not isinstance(replacement, dict):
                raise ApplicationServiceError(
                    "vme.invalid_request", "command.timeline must be an object"
                )
            previous = timeline
            project["timeline"] = replacement
            return (
                project,
                ["timeline"],
                {"type": "replace_timeline", "timeline": previous},
            )

        if command_type == "set_output":
            _fields(command, {"type", "output"})
            replacement = _clone(command.get("output"))
            if not isinstance(replacement, dict):
                raise ApplicationServiceError(
                    "vme.invalid_request", "command.output must be an object"
                )
            previous = project["output"]
            project["output"] = replacement
            return project, ["output"], {"type": "set_output", "output": previous}

        if command_type == "renumber_tracks":
            # Exact layer reorder: every clip and beat-source track reference
            # follows its layer, and the inverse restores the prior numbers.
            _fields(command, {"type", "mapping"})
            raw_mapping = command.get("mapping")
            if (
                not isinstance(raw_mapping, (list, tuple))
                or not 1 <= len(raw_mapping) <= MAX_VME_TRACKS
            ):
                raise ApplicationServiceError(
                    "vme.invalid_request",
                    f"command.mapping must list 1 to {MAX_VME_TRACKS} track moves",
                )
            existing_tracks = {int(item["track"]) for item in tracks}
            mapping: dict[int, int] = {}
            for row_index, row in enumerate(raw_mapping):
                if not isinstance(row, Mapping) or set(row) != {"from", "to"}:
                    raise ApplicationServiceError(
                        "vme.invalid_request",
                        "each mapping row must contain exactly from and to",
                    )
                source_track = _integer(
                    row.get("from"), f"command.mapping[{row_index}].from",
                    minimum=0, maximum=200,
                )
                target_track = _integer(
                    row.get("to"), f"command.mapping[{row_index}].to",
                    minimum=0, maximum=200,
                )
                if source_track not in existing_tracks:
                    raise ApplicationServiceError(
                        "vme.entity_not_found", "VME entity was not found", status=404
                    )
                if source_track in mapping:
                    raise ApplicationServiceError(
                        "vme.invalid_request", "command.mapping repeats a track"
                    )
                mapping[source_track] = target_track
            moved = {source: target for source, target in mapping.items() if source != target}
            if not moved:
                raise ApplicationServiceError(
                    "vme.invalid_request", "command.mapping changes no track"
                )
            renumbered = [moved.get(number, number) for number in existing_tracks]
            if len(set(renumbered)) != len(renumbered):
                raise ApplicationServiceError(
                    "vme.track_conflict",
                    "track renumbering would merge tracks",
                    status=409,
                )
            for track in tracks:
                track["track"] = moved.get(int(track["track"]), int(track["track"]))
            tracks.sort(key=lambda item: int(item["track"]))
            moved_clips: list[str] = []
            for clip in clips:
                number = clip.get("track")
                if isinstance(number, int) and number in moved:
                    clip["track"] = moved[number]
                    moved_clips.append(str(clip["id"]))
            remap_track_references(timeline, moved)
            return (
                project,
                [
                    *(f"track:{number}" for number in sorted({*moved, *moved.values()})),
                    *moved_clips,
                ],
                {
                    "type": "renumber_tracks",
                    "mapping": [
                        {"from": target, "to": source}
                        for source, target in sorted(moved.items())
                    ],
                },
            )

        if command_type == "duplicate_track":
            # Donor "Dup": copy a layer's settings and clips into a free layer.
            # Analyzed beat attachments are bound to the original clips, so
            # copies start without them.
            _fields(command, {"type", "track", "to_track", "clip_ids", "name"})
            source_track = _integer(
                command.get("track"), "command.track", minimum=0, maximum=200
            )
            target_track = _integer(
                command.get("to_track"), "command.to_track", minimum=0, maximum=200
            )
            _source_index, source = _find(tracks, "track", source_track)
            if any(int(item["track"]) == target_track for item in tracks):
                raise ApplicationServiceError(
                    "vme.track_conflict", "to_track already exists", status=409
                )
            if len(tracks) >= MAX_VME_TRACKS:
                raise ApplicationServiceError(
                    "vme.track_limit", "the project has the maximum number of tracks",
                    status=409,
                )
            originals = [clip for clip in clips if clip.get("track") == source_track]
            raw_ids = command.get("clip_ids")
            if not isinstance(raw_ids, (list, tuple)) or len(raw_ids) != len(originals):
                raise ApplicationServiceError(
                    "vme.invalid_request",
                    "command.clip_ids must name one new id per clip on the track",
                )
            new_ids = [
                _entity(value, f"command.clip_ids[{index}]")
                for index, value in enumerate(raw_ids)
            ]
            if len(set(new_ids)) != len(new_ids) or {
                str(clip["id"]) for clip in clips
            } & set(new_ids):
                raise ApplicationServiceError(
                    "vme.clip_conflict", "new clip ids must be unique and unused",
                    status=409,
                )
            if len(clips) + len(originals) > MAX_VME_CLIPS:
                raise ApplicationServiceError(
                    "vme.clip_limit", "the project has the maximum number of clips",
                    status=409,
                )
            duplicate = {
                key: _clone(value) for key, value in source.items() if key != "beat_sources"
            }
            duplicate.update({"track": target_track, "solo": False, "locked": False})
            name = command.get("name")
            if name is not None:
                duplicate["name"] = _text(name, "command.name", maximum=120)
            elif source.get("name"):
                duplicate["name"] = f"{source['name']} copy"[:120]
            tracks.append(duplicate)
            tracks.sort(key=lambda item: int(item["track"]))
            for original, new_id in zip(originals, new_ids):
                clone = {
                    key: _clone(value)
                    for key, value in original.items()
                    if key != "beat_sources"
                }
                clone.update({"id": new_id, "track": target_track})
                clips.append(clone)
            return (
                project,
                [f"track:{target_track}", *new_ids],
                {"type": "remove_track", "track": target_track, "cascade": True},
            )

        if command_type == "set_audio_ducking":
            _fields(
                command,
                {"type", "enabled", "threshold", "ratio", "attack_ms", "release_ms", "makeup"},
            )
            previous_ducking = _clone(timeline.get("audio_ducking"))
            enabled = bool(command.get("enabled", True))
            if not enabled:
                timeline.pop("audio_ducking", None)
            else:
                duck_cfg: dict[str, Any] = {"enabled": True}
                for key in ("threshold", "ratio", "attack_ms", "release_ms", "makeup"):
                    if key in command and command[key] is not None:
                        duck_cfg[key] = float(command[key])
                timeline["audio_ducking"] = duck_cfg
            inverse_cmd: dict[str, Any] = (
                {"type": "set_audio_ducking", "enabled": False}
                if not isinstance(previous_ducking, Mapping) or not previous_ducking.get("enabled")
                else {"type": "set_audio_ducking", **dict(previous_ducking)}
            )
            return project, ["timeline:audio_ducking"], inverse_cmd

        if command_type == "add_graphic_card":
            from .vme_graphics import render_vme_graphic_png

            _fields(
                command,
                {
                    "type",
                    "template",
                    "title",
                    "subtitle",
                    "kicker",
                    "badge_text",
                    "cta",
                    "position",
                    "accent_color",
                    "secondary_color",
                    "background_color",
                    "background_opacity",
                    "text_color",
                    "subtitle_color",
                    "image_artifact_id",
                    "rect",
                    "dim_opacity",
                    "steps",
                    "width",
                    "height",
                    "media_id",
                    "display_name",
                    "clip_id",
                    "track",
                    "timeline_start",
                    "duration",
                    "intro",
                    "outro",
                    "place_clip",
                },
            )
            output_cfg = project.get("output") if isinstance(project.get("output"), Mapping) else {}
            spec = dict(command)
            spec.setdefault("width", int(output_cfg.get("width", 1920)))
            spec.setdefault("height", int(output_cfg.get("height", 1080)))
            png_bytes, meta = render_vme_graphic_png(spec, artifacts=artifacts)
            sha256 = hashlib.sha256(png_bytes).hexdigest()
            artifact_id = f"sha256:{sha256}"
            try:
                manifest = artifacts.put_bytes(
                    png_bytes,
                    media_type="image/png",
                    producer="agent-rocko.vme.graphics",
                )
            except ProductArtifactConflict:
                manifest = artifacts.verify(artifact_id)
            media_id = _entity(
                command.get("media_id") or f"graphic-{meta['template']}-{sha256[:12]}",
                "command.media_id",
            )
            display = command.get("display_name") or f"{meta['template']}: {str(command.get('title') or '')[:48]}".strip(": ")
            try:
                _idx, existing = _find(media_bin, "media_id", media_id)
                if existing.get("artifact_id") != manifest.artifact_id:
                    raise ApplicationServiceError(
                        "vme.media_conflict",
                        "media_id belongs to another artifact",
                        status=409,
                    )
            except ApplicationServiceError as exc:
                if exc.code == "vme.media_conflict":
                    raise
                media_bin.append(_public_media(manifest, media_id, str(display)[:120]))

            affected_ids = [media_id, manifest.artifact_id]
            place_clip = command.get("place_clip")
            should_place = (
                bool(place_clip)
                if place_clip is not None
                else ("timeline_start" in command or "duration" in command or "track" in command)
            )
            if should_place:
                target_track = command.get("track")
                if target_track is None:
                    video_tracks = [int(t["track"]) for t in tracks if t.get("type") == "video"]
                    target_track = min(video_tracks) if video_tracks else 0
                if isinstance(target_track, bool) or not isinstance(target_track, int):
                    raise ApplicationServiceError("vme.invalid_request", "track must be an integer")
                if not any(int(t["track"]) == target_track for t in tracks):
                    tracks.append({"track": target_track, "type": "video", "name": f"Graphic {target_track}"})
                    tracks.sort(key=lambda item: int(item["track"]))
                t_start = float(command.get("timeline_start", 0.0))
                t_dur = float(command.get("duration", 4.0))
                if t_start < 0 or t_dur <= 0:
                    raise ApplicationServiceError("vme.invalid_request", "timeline_start must be >= 0 and duration > 0")
                clip_id = _entity(
                    command.get("clip_id") or f"clip-graphic-{sha256[:12]}-{len(clips)}",
                    "command.clip_id",
                )
                clip_obj: dict[str, Any] = {
                    "id": clip_id,
                    "type": "image",
                    "media_id": media_id,
                    "track": target_track,
                    "timeline_start": t_start,
                    "in_time": 0.0,
                    "out_time": t_dur,
                    "duration": t_dur,
                }
                if isinstance(command.get("intro"), Mapping):
                    clip_obj["intro"] = _clone(command["intro"])
                if isinstance(command.get("outro"), Mapping):
                    clip_obj["outro"] = _clone(command["outro"])
                clips.append(clip_obj)
                affected_ids.append(clip_id)
            return (
                project,
                affected_ids,
                {"type": "remove_media", "media_id": media_id, "cascade": True},
            )

        if command_type == "compound":
            _fields(command, {"type", "commands"})
            commands = command.get("commands")
            if not isinstance(commands, (list, tuple)) or not commands:
                raise ApplicationServiceError(
                    "vme.invalid_request",
                    "compound commands must contain at least one item",
                )
            # One nesting level is flattened so the inverse of an inverse (for
            # example redo of a cascaded layer delete) stays applicable.
            flattened: list[Any] = []
            for item in commands:
                if isinstance(item, Mapping) and item.get("type") == "compound":
                    inner = item.get("commands")
                    if not isinstance(inner, (list, tuple)) or any(
                        isinstance(entry, Mapping) and entry.get("type") == "compound"
                        for entry in inner
                    ):
                        raise ApplicationServiceError(
                            "vme.invalid_request",
                            "compound commands may nest only one level",
                        )
                    flattened.extend(inner)
                else:
                    flattened.append(item)
            if not 1 <= len(flattened) <= MAX_VME_COMPOUND_COMMANDS:
                raise ApplicationServiceError(
                    "vme.invalid_request",
                    f"compound commands must contain 1 to {MAX_VME_COMPOUND_COMMANDS} items",
                )
            affected: list[str] = []
            inverses: list[Mapping[str, Any]] = []
            for item in flattened:
                if not isinstance(item, Mapping):
                    raise ApplicationServiceError(
                        "vme.invalid_request",
                        "compound command items must be objects",
                    )
                project, item_affected, item_inverse = _timeline_transform(
                    item, artifacts
                )(project)
                affected.extend(item_affected)
                if item_inverse.get("type") == "compound":
                    inverses[0:0] = list(item_inverse.get("commands") or ())
                else:
                    inverses.insert(0, item_inverse)
            return (
                project,
                list(dict.fromkeys(affected)),
                {"type": "compound", "commands": inverses},
            )

        raise AssertionError("unhandled VME command")

    return apply


def _project_render_preflight(
    authority: VmeApplicationAuthority, selector: Mapping[str, str]
) -> dict[str, Any]:
    """Adapt immutable AR artifact identities into the pure donor preflight."""

    loaded = authority.load(selector)
    project = loaded["project"]
    timeline = project["timeline"]
    media = {
        str(item["media_id"]): item
        for item in project["media_bin"]
        if isinstance(item, Mapping)
    }
    clips: list[dict[str, Any]] = []
    for raw_clip in timeline["clips"]:
        clip = _clone(raw_clip)
        if not isinstance(clip, dict):
            raise ApplicationServiceError(
                "vme.render_preflight_invalid", "Timeline clip is invalid", status=409
            )
        if clip.get("placeholder") is not None:
            raise ApplicationServiceError(
                "vme.render_preflight_blocked",
                "Timeline contains an unresolved durable-job placeholder",
                status=409,
            )
        if str(clip.get("type", "video")).lower() != "text":
            media_id = clip.get("media_id")
            item = media.get(str(media_id))
            if item is None:
                raise ApplicationServiceError(
                    "vme.render_preflight_blocked",
                    "Timeline clip does not resolve to registered immutable media",
                    status=409,
                )
            manifest = authority.artifacts.verify(str(item["artifact_id"]))
            # This path exists only in the private compiler copy. The persisted
            # project and returned preflight retain artifact identities only.
            clip["path"] = os.fspath(authority.artifacts.root / manifest.relative_path)
        clips.append(clip)
    if not clips:
        raise ApplicationServiceError(
            "vme.render_preflight_blocked", "Timeline has no clips", status=409
        )
    raw_transition_pairs = timeline.get("transition_pairs")
    preflight = build_vme_render_preflight(
        clips,
        dict(project["output"]),
        transition_pairs=list(raw_transition_pairs) if raw_transition_pairs else None,
        legacy_transitions=list(timeline.get("transitions") or []),
        intro=timeline.get("intro"),
        outro=timeline.get("outro"),
    )
    manifest = new_vme_render_manifest(preflight, clips)
    return {
        "schema_version": 1,
        "selector": loaded["selector"],
        "revision": loaded["revision"],
        "change_token": loaded["change_token"],
        "render_contract": public_vme_render_contract(),
        "render_contract_sha256": vme_render_contract_digest(),
        "donor_commit": VME_RENDER_CONTRACT_DONOR_COMMIT,
        "preflight": preflight,
        "render_manifest": manifest,
        "ffmpeg_compiler": vme_ffmpeg_compiler_capabilities(),
        "source_paths_exposed": False,
        "executes_ffmpeg": False,
        "loads_models": False,
    }


# The actions timeline_handle() handles, stated once: its own first refusal and the tool check before an approval card (through
# the service binding's actions) both read this set; test_service_actions_before_card keeps it equal to the dispatcher.
VME_TIMELINE_ACTIONS = frozenset({
    "apply", "beat_markers", "capabilities", "events", "import_subtitles", "ingest_media", "preview",
    "render_contract", "render_preflight",
})


# The actions project_handle() handles, stated once: its own first refusal and the tool check before an approval card (through
# the service binding's actions) both read this set; test_service_actions_before_card keeps it equal to the dispatcher.
VME_PROJECT_ACTIONS = frozenset({
    "capabilities", "create", "delete", "import_donor", "import_preview", "list", "load", "production_create",
    "production_preview", "quarantine", "replace",
})


# The actions media_upload_handle() handles, stated once: its own first refusal and the tool check before an approval card (through
# the service binding's actions) both read this set; test_service_actions_before_card keeps it equal to the dispatcher.
VME_MEDIA_UPLOAD_ACTIONS = frozenset({"abort", "begin", "capabilities", "chunk", "finish", "status"})


def build_vme_application_service_bindings(
    authority: VmeApplicationAuthority,
) -> tuple[ApplicationServiceBinding, ...]:
    if not isinstance(authority, VmeApplicationAuthority):
        raise TypeError("authority must be VmeApplicationAuthority")

    def media_upload_handle(
        context: ApplicationServiceContext, payload: Mapping[str, Any]
    ) -> Mapping[str, Any]:
        try:
            action = _text(payload.get("action"), "action", maximum=16)
            if not isinstance(action, str) or action not in VME_MEDIA_UPLOAD_ACTIONS:
                raise ApplicationServiceError(
                "vme.action_unsupported",
                "Media upload action is unsupported. Supported actions: "
                + ", ".join(sorted(VME_MEDIA_UPLOAD_ACTIONS)),
            )
            owner = context.principal.principal_id
            if action == "capabilities":
                _fields(payload, {"action"})
                return {
                    "schema_version": 1,
                    "actions": ["capabilities", "begin", "status", "chunk", "finish", "abort"],
                    "maximum_file_bytes": MAX_VME_UPLOAD_BYTES,
                    "maximum_chunk_bytes": MAX_VME_UPLOAD_CHUNK_BYTES,
                    "allowed_media_types": sorted(VME_INLINE_MEDIA_TYPES),
                    "requires_project_registration": True,
                    "filesystem_paths_allowed": False,
                    "urls_allowed": False,
                }
            if action == "begin":
                _fields(payload, {"action", "upload_id", "media_type", "size_bytes"})
                return authority.media_uploads.begin(
                    owner, payload.get("upload_id"), payload.get("media_type"),
                    payload.get("size_bytes"),
                )
            if action == "status":
                _fields(payload, {"action", "upload_id"})
                return authority.media_uploads.status(owner, payload.get("upload_id"))
            if action == "chunk":
                _fields(payload, {"action", "upload_id", "offset", "content", "sha256"})
                return authority.media_uploads.append(
                    owner, payload.get("upload_id"), payload.get("offset"),
                    payload.get("content"), payload.get("sha256"),
                    check_active=lambda: _ensure_request_active(context),
                )
            if action == "finish":
                _fields(payload, {"action", "upload_id"})
                return authority.media_uploads.finish(
                    owner, payload.get("upload_id"),
                    check_active=lambda: _ensure_request_active(context),
                )
            if action == "abort":
                _fields(payload, {"action", "upload_id"})
                return authority.media_uploads.abort(owner, payload.get("upload_id"))
            raise ApplicationServiceError(
                "vme.action_unsupported",
                "Media upload action is unsupported. Supported actions: "
                + ", ".join(sorted(VME_MEDIA_UPLOAD_ACTIONS)),
            )
        except VmeMediaUploadError as exc:
            raise ApplicationServiceError(exc.code, exc.message, status=exc.status) from exc
        except ProductArtifactCancellationError as exc:
            _ensure_request_active(context)
            raise ApplicationServiceError("vme.request_cancelled", "Media upload was cancelled", status=409) from exc
        except (ProductArtifactError, ProductArtifactConflict, KeyError) as exc:
            raise ApplicationServiceError(
                "vme.artifact_conflict", "Media artifact publication failed", status=409
            ) from exc
        except (TypeError, ValueError) as exc:
            raise ApplicationServiceError("vme.invalid_request", str(exc), status=400) from None

    def project_handle(
        context: ApplicationServiceContext, payload: Mapping[str, Any]
    ) -> Mapping[str, Any]:
        try:
            action = _text(payload.get("action"), "action", maximum=32)
            if not isinstance(action, str) or action not in VME_PROJECT_ACTIONS:
                raise ApplicationServiceError(
                    "vme.action_unsupported",
                    "VME project action is unsupported. Supported actions: "
                    + ", ".join(sorted(VME_PROJECT_ACTIONS)),
                )
            if action == "capabilities":
                _fields(payload, {"action"})
                return {
                    "schema": authority.projects.schema(),
                    "actions": [
                        "capabilities",
                        "list",
                        "load",
                        "create",
                        "production_preview",
                        "production_create",
                        "replace",
                        "delete",
                        "quarantine",
                        "import_preview",
                        "import_donor",
                    ],
                    "artifact_identity_required": True,
                    "filesystem_paths_allowed": False,
                    "production": {
                        "schema": VME_PRODUCTION_SCHEMA,
                        "maximum_shots": MAX_VME_PRODUCTION_SHOTS,
                        "maximum_audio_tracks": MAX_VME_PRODUCTION_AUDIO_TRACKS,
                        "provider_calls": False,
                        "loads_models": False,
                    },
                }
            if action == "list":
                _fields(payload, {"action"})
                return authority.list_projects()
            if action in {"import_preview", "import_donor"}:
                from .vme_project_import import inspect_donor_project, archive_donor_project
                allowed = {"action", "source_text", "media_map"}
                if action == "import_donor":
                    allowed |= {"project", "command_id", "idempotency_key", "expected_source_sha256"}
                _fields(payload, allowed)
                reviewed = inspect_donor_project(payload.get("source_text"), payload.get("media_map", {}), authority.artifacts)
                if action == "import_preview":
                    return reviewed
                if payload.get("expected_source_sha256") != reviewed["source_sha256"]:
                    raise ApplicationServiceError("vme.project_conflict", "Donor JSON changed after review", status=409)
                selector = _selector(payload)
                if selector["kind"] != "named":
                    raise ValueError("Import requires a new named project")
                original = archive_donor_project(payload["source_text"], authority.artifacts)
                document = reviewed["project"]
                document["donor_import"] = {"original_artifact_id": original.artifact_id, "source_sha256": reviewed["source_sha256"]}
                return authority.create_named(owner_id=context.principal.principal_id, payload={
                    "action": "import_donor", "project": dict(selector), "command_id": payload.get("command_id"),
                    "idempotency_key": payload.get("idempotency_key"), "document": document})
            if action == "load":
                try:
                    _fields(payload, {"action", "project"})
                    selector = _selector(payload)
                except ApplicationServiceError as exc:
                    raise ApplicationServiceError(
                        exc.code,
                        exc.message + '. For a named project use '
                        '{"action":"load","project":{"kind":"named","name":"<project name>"}}; '
                        'omit project to read the current project.',
                        status=exc.status,
                    ) from exc
                return authority.load(selector)
            if action == "create":
                _fields(
                    payload,
                    {"action", "project", "command_id", "idempotency_key", "document"},
                )
                return authority.create_named(
                    owner_id=context.principal.principal_id, payload=payload
                )
            if action == "production_preview":
                _fields(payload, {"action", "project", "production"})
                selector = _selector(payload)
                production = payload.get("production")
                if not isinstance(production, Mapping):
                    raise ApplicationServiceError(
                        "vme.invalid_request", "production must be an object"
                    )
                built = build_vme_production_project(
                    authority.artifacts,
                    production,
                    project_name=selector.get("name"),
                )
                return {**built, "dry_run": True, "project_selector": dict(selector)}
            if action == "production_create":
                _fields(
                    payload,
                    {
                        "action",
                        "project",
                        "command_id",
                        "idempotency_key",
                        "production",
                    },
                )
                selector = _selector(payload)
                if selector["kind"] != "named":
                    raise ApplicationServiceError(
                        "vme.invalid_request",
                        "production_create requires a named project",
                    )
                production = payload.get("production")
                if not isinstance(production, Mapping):
                    raise ApplicationServiceError(
                        "vme.invalid_request", "production must be an object"
                    )
                built = build_vme_production_project(
                    authority.artifacts,
                    production,
                    project_name=selector["name"],
                )
                receipt = authority.create_named(
                    owner_id=context.principal.principal_id,
                    payload={
                        "project": dict(selector),
                        "command_id": payload.get("command_id"),
                        "idempotency_key": payload.get("idempotency_key"),
                        "document": built["project"],
                    },
                )
                return {
                    **dict(receipt),
                    "production_summary": built["summary"],
                    "warnings": built["warnings"],
                }
            if action == "quarantine":
                _fields(payload, {"action", "project", "expected_change_token", "confirm",
                                  "command_id", "idempotency_key"})
                return authority.quarantine_unreadable(
                    owner_id=context.principal.principal_id, payload=payload
                )
            if action == "delete":
                _fields(
                    payload,
                    {
                        "action",
                        "project",
                        "expected_revision",
                        "confirm",
                        "command_id",
                        "idempotency_key",
                    },
                )
                return authority.delete_named(
                    owner_id=context.principal.principal_id, payload=payload
                )
            if action == "replace":
                allowed = {
                    "action",
                    "project",
                    "expected_revision",
                    "expected_change_token",
                    "command_id",
                    "idempotency_key",
                    "document",
                }
                _fields(payload, allowed)
                document = payload.get("document")
                if not isinstance(document, Mapping):
                    raise ApplicationServiceError(
                        "vme.invalid_request", "document must be an object"
                    )

                def replace(
                    current: dict[str, Any],
                ) -> tuple[dict[str, Any], list[str], Mapping[str, Any]]:
                    proposed = _clone(document)
                    if not isinstance(proposed, dict):
                        raise ApplicationServiceError(
                            "vme.invalid_request", "document must be an object"
                        )
                    proposed.setdefault("schema", VME_PROJECT_SCHEMA)
                    proposed.setdefault("version", VME_PROJECT_VERSION)
                    return (
                        proposed,
                        ["project"],
                        {
                            "type": "restore_project_revision",
                            "revision": current.get("revision", 0),
                            "change_token": _hash(current),
                        },
                    )

                return authority.execute(
                    capability_id="vme.projects",
                    owner_id=context.principal.principal_id,
                    payload=payload,
                    transform=replace,
                    event_type="vme.project.revised",
                )
            raise ApplicationServiceError(
                "vme.action_unsupported", "VME project action is unsupported"
            )
        except ApplicationServiceError:
            raise
        except FileNotFoundError:
            raise ApplicationServiceError(
                "vme.project_not_found", "VME project was not found", status=404
            ) from None
        except VmeProjectConflictError as exc:
            raise ApplicationServiceError(
                "vme.project_conflict", str(exc), status=409
            ) from None
        except (ProductArtifactError, ProductArtifactConflict, KeyError) as exc:
            raise ApplicationServiceError(
                "vme.artifact_conflict",
                "VME artifact verification failed",
                status=409,
            ) from exc
        except (TypeError, ValueError) as exc:
            raise ApplicationServiceError(
                "vme.invalid_request", str(exc), status=400
            ) from None

    def timeline_handle(
        context: ApplicationServiceContext, payload: Mapping[str, Any]
    ) -> Mapping[str, Any]:
        try:
            action = _text(payload.get("action"), "action", maximum=32)
            if not isinstance(action, str) or action not in VME_TIMELINE_ACTIONS:
                raise ApplicationServiceError(
                    "vme.action_unsupported",
                    "VME timeline action is unsupported. Supported actions: "
                    + ", ".join(sorted(VME_TIMELINE_ACTIONS)),
                )
            if action == "capabilities":
                _fields(payload, {"action"})
                return {
                    "schema_version": VME_TIMELINE_COMMAND_SCHEMA_VERSION,
                    "actions": [
                        "capabilities",
                        "render_contract",
                        "render_preflight",
                        "beat_markers",
                        "ingest_media",
                        "import_subtitles",
                        "preview",
                        "apply",
                        "events",
                    ],
                    "command_types": sorted(_COMMAND_TYPES),
                    "limits": {
                        "media_items": MAX_VME_MEDIA_ITEMS,
                        "clips": MAX_VME_CLIPS,
                        "tracks": MAX_VME_TRACKS,
                        "transitions": MAX_VME_TRANSITIONS,
                    },
                    "artifact_identity_required": True,
                    "optimistic_concurrency_required": True,
                    "durable_idempotency": True,
                    "ordered_events": True,
                    "media_ingress": {
                        "action": "ingest_media",
                        "content_encoding": "base64",
                        "maximum_decoded_bytes": MAX_VME_INLINE_MEDIA_BYTES,
                        "allowed_media_types": sorted(VME_INLINE_MEDIA_TYPES),
                        "requires_declared_size": True,
                        "requires_declared_sha256": True,
                        "filesystem_paths_allowed": False,
                        "urls_allowed": False,
                        "content_returned": False,
                        "read_capability_id": "artifacts.read",
                        "content_capability_id": "artifacts.content",
                    },
                    "subtitle_import": {
                        "action": "import_subtitles",
                        "input_formats": ["cues", "srt_text", "srt_artifact_id"],
                        "maximum_cues": MAX_VME_SUBTITLE_CUES,
                        "maximum_srt_utf8_bytes": MAX_VME_SUBTITLE_SOURCE_BYTES,
                        "filesystem_paths_allowed": False,
                        "urls_allowed": False,
                        "storage": "typed_text_clips",
                        "render_path": "vme.render",
                    },
                    "render_contract": "vme.render-contract/2",
                    "render_contract_sha256": vme_render_contract_digest(),
                    "transition_types": len(
                        public_vme_render_contract()["transitions"]["types"]
                    ),
                    "render_preflight_executes_ffmpeg": False,
                    "ffmpeg_compiler": vme_ffmpeg_compiler_capabilities(),
                }
            if action == "render_contract":
                _fields(payload, {"action"})
                return {
                    "contract": public_vme_render_contract(),
                    "sha256": vme_render_contract_digest(),
                    "donor_commit": VME_RENDER_CONTRACT_DONOR_COMMIT,
                }
            if action == "render_preflight":
                _fields(payload, {"action", "project"})
                return _project_render_preflight(authority, _selector(payload))
            if action == "beat_markers":
                from .vme_beat_markers import analyzed_beat_markers
                from .vme_beat_artifacts import VmeBeatArtifactError

                _fields(payload, {"action", "project", "source_id", "limit",
                                  "expected_revision", "expected_change_token"})
                _ensure_request_active(context)
                selector = _selector(payload)
                loaded = authority.load(selector)
                authority._expected(payload, loaded)
                source_id = _entity(payload.get("source_id"), "source_id")
                limit = _integer(payload.get("limit", 500), "limit", minimum=1, maximum=20_000)

                def check_cancelled() -> bool:
                    _ensure_request_active(context)
                    return False

                try:
                    markers = analyzed_beat_markers(loaded["project"], authority.artifacts, source_id,
                                                    limit=limit, cancel_check=check_cancelled)
                except VmeBeatArtifactError as exc:
                    raise ApplicationServiceError(
                        "vme.artifact_conflict", "Saved beat analysis failed verification; analyze the audio source again", status=409,
                    ) from exc
                _ensure_request_active(context)
                authority._expected(payload, authority.load(selector))
                return {"schema_version": 1, "selector": dict(selector),
                        "revision": loaded["revision"], "change_token": loaded["change_token"], **markers}
            if action == "import_subtitles":
                _fields(
                    payload,
                    {
                        "action",
                        "project",
                        "expected_revision",
                        "expected_change_token",
                        "command_id",
                        "idempotency_key",
                        "cues",
                        "srt_text",
                        "srt_artifact_id",
                        "track",
                        "start_offset_seconds",
                        "text_style",
                        "replace_existing",
                    },
                )
                _ensure_request_active(context)
                has_cues = "cues" in payload
                has_srt = "srt_text" in payload
                has_artifact = "srt_artifact_id" in payload
                if sum((has_cues, has_srt, has_artifact)) != 1:
                    raise ApplicationServiceError(
                        "vme.invalid_request",
                        "provide exactly one of cues, srt_text, or srt_artifact_id",
                    )
                if has_artifact:
                    artifact_id = payload["srt_artifact_id"]
                    if not isinstance(artifact_id, str) or _ARTIFACT_ID.fullmatch(artifact_id) is None:
                        raise ApplicationServiceError(
                            "vme.invalid_request", "srt_artifact_id must be a CAS artifact identity"
                        )
                    manifest = authority.artifacts.verify(artifact_id)
                    base_media_type = (
                        str(manifest.media_type or "").split(";", 1)[0].strip().lower()
                    )
                    if (
                        base_media_type
                        not in {"application/x-subrip", "text/srt", "text/x-srt"}
                        or manifest.size_bytes > MAX_VME_SUBTITLE_SOURCE_BYTES
                    ):
                        raise ApplicationServiceError(
                            "vme.invalid_request", "SRT artifact has the wrong type or exceeds the subtitle limit"
                        )
                    _ensure_request_active(context)
                    try:
                        srt_text = b"".join(authority.artifacts.iter_verified_range(manifest)).decode("utf-8-sig")
                    except UnicodeDecodeError as exc:
                        raise ApplicationServiceError(
                            "vme.invalid_request", "SRT artifact must contain UTF-8 text"
                        ) from exc
                    _ensure_request_active(context)
                cues = (
                    normalize_subtitle_cues(payload.get("cues"))
                    if has_cues
                    else parse_srt_subtitles(payload.get("srt_text") if has_srt else srt_text)
                )
                track_id = _integer(
                    payload.get("track", 2), "track", minimum=0, maximum=200
                )
                offset = normalize_subtitle_offset(
                    payload.get("start_offset_seconds", 0.0)
                )
                style = normalize_subtitle_style(payload.get("text_style"))
                replace_existing = payload.get("replace_existing", False)
                if not isinstance(replace_existing, bool):
                    raise ApplicationServiceError(
                        "vme.invalid_request", "replace_existing must be boolean"
                    )
                command_id = _opaque(payload.get("command_id"), "command_id")
                identity_namespace = hashlib.sha256(
                    command_id.encode("utf-8")
                ).hexdigest()[:16]
                imported_clips = list(
                    build_subtitle_clips(
                        cues,
                        track=track_id,
                        start_offset_seconds=offset,
                        text_style=style,
                        identity_namespace=identity_namespace,
                    )
                )
                _ensure_request_active(context)

                def import_subtitles(
                    project: dict[str, Any],
                ) -> tuple[dict[str, Any], list[str], Mapping[str, Any]]:
                    _ensure_request_active(context)
                    prior_subtitles = [
                        dict(clip)
                        for clip in project["timeline"]["clips"]
                        if clip.get("track") == track_id
                        and clip.get("source") == "subtitle"
                    ]
                    replacements = (
                        imported_clips
                        if replace_existing
                        else [*prior_subtitles, *imported_clips]
                    )
                    result = _timeline_transform(
                        {
                            "type": "set_subtitle_clips",
                            "track": track_id,
                            "clips": replacements,
                            "create_track": True,
                        },
                        authority.artifacts,
                    )(project)
                    _ensure_request_active(context)
                    return result

                receipt = authority.execute(
                    capability_id="vme.timeline",
                    owner_id=context.principal.principal_id,
                    payload=payload,
                    transform=import_subtitles,
                    event_type="vme.subtitles.imported",
                )
                return {
                    **dict(receipt),
                    "subtitle_import": {
                        "input_format": "cues" if has_cues else "srt_text" if has_srt else "srt_artifact_id",
                        "cue_count": len(cues),
                        "clip_count": len(imported_clips),
                        "track": track_id,
                        "start_offset_seconds": offset,
                        "replace_existing": replace_existing,
                        "filesystem_paths_accepted": False,
                        "urls_accepted": False,
                        "stored_as": "typed_text_clips",
                    },
                }
            if action == "ingest_media":
                _fields(
                    payload,
                    {
                        "action",
                        "project",
                        "expected_revision",
                        "expected_change_token",
                        "command_id",
                        "idempotency_key",
                        "media_id",
                        "display_name",
                        "media_type",
                        "size_bytes",
                        "sha256",
                        "content_encoding",
                        "content",
                    },
                )
                content, media_type, size_bytes, sha256 = _decode_inline_media(
                    context, payload
                )
                artifact_id = "sha256:" + sha256
                media_id = payload.get("media_id") or "media-" + sha256[:20]
                media_id = _entity(media_id, "media_id")
                display_name = payload.get("display_name")
                if display_name is not None:
                    display_name = _text(display_name, "display_name")
                    if (
                        display_name in {".", ".."}
                        or "\x00" in display_name
                        or "/" in display_name
                        or "\\" in display_name
                    ):
                        raise ApplicationServiceError(
                            "vme.invalid_request",
                            "display_name must not contain a filesystem path",
                        )
                registration = {
                    "type": "register_artifact",
                    "artifact_id": artifact_id,
                    "media_id": media_id,
                    **(
                        {"display_name": display_name}
                        if display_name is not None
                        else {}
                    ),
                }
                selector = _selector(payload)
                execution_payload = {
                    "action": "ingest_media",
                    "project": selector,
                    "command_id": payload.get("command_id"),
                    "idempotency_key": payload.get("idempotency_key"),
                    "media_type": media_type,
                    "size_bytes": size_bytes,
                    "sha256": sha256,
                    "content_encoding": "base64",
                    "media_id": media_id,
                    **(
                        {"display_name": display_name}
                        if display_name is not None
                        else {}
                    ),
                }
                for expected_field in (
                    "expected_revision",
                    "expected_change_token",
                ):
                    if expected_field in payload:
                        execution_payload[expected_field] = payload[expected_field]

                def ingest(
                    project: dict[str, Any],
                ) -> tuple[dict[str, Any], list[str], Mapping[str, Any]]:
                    _ensure_request_active(context)
                    for item in project["media_bin"]:
                        if (
                            not isinstance(item, Mapping)
                            or item.get("media_id") != media_id
                        ):
                            continue
                        if item.get("artifact_id") != artifact_id:
                            raise ApplicationServiceError(
                                "vme.media_conflict",
                                "media_id belongs to another artifact",
                                status=409,
                            )
                        break
                    else:
                        if len(project["media_bin"]) >= MAX_VME_MEDIA_ITEMS:
                            raise ApplicationServiceError(
                                "vme.media_limit_exceeded",
                                "VME project media inventory is full",
                                status=409,
                            )

                    def cancel_check() -> bool:
                        return context.cancelled() or context.deadline_expired()

                    try:
                        try:
                            manifest = authority.artifacts.verify(
                                artifact_id,
                                cancel_check=cancel_check,
                            )
                        except KeyError:
                            try:
                                manifest = authority.artifacts.put_bytes(
                                    content,
                                    media_type=media_type,
                                    producer="agent-rocko.vme.ingress",
                                    cancel_check=cancel_check,
                                )
                            except ProductArtifactConflict:
                                manifest = authority.artifacts.verify(
                                    artifact_id,
                                    cancel_check=cancel_check,
                                )
                    except ProductArtifactCancellationError as exc:
                        _ensure_request_active(context)
                        raise ApplicationServiceError(
                            "vme.request_cancelled",
                            "VME media ingestion was cancelled",
                            status=409,
                        ) from exc
                    if (
                        manifest.artifact_id != artifact_id
                        or manifest.sha256 != sha256
                        or manifest.size_bytes != size_bytes
                        or not same_verified_media_type(manifest.media_type, media_type)
                    ):
                        raise ApplicationServiceError(
                            "vme.artifact_conflict",
                            "Existing CAS metadata differs from the verified media",
                            status=409,
                        )
                    # storage-engine rework 2: existing bytes keep their producer; record the person's copy.
                    authority.artifacts.mark_imported(
                        manifest.artifact_id, producer="agent-rocko.vme.ingress"
                    )
                    _ensure_request_active(context)
                    return _timeline_transform(
                        registration,
                        authority.artifacts,
                        preverified_manifest=manifest,
                    )(project)

                receipt = authority.execute(
                    capability_id="vme.timeline",
                    owner_id=context.principal.principal_id,
                    payload=execution_payload,
                    transform=ingest,
                    event_type="vme.media.ingested",
                )
                manifest = authority.artifacts.require(artifact_id)
                return {
                    **dict(receipt),
                    "media": _public_media(manifest, media_id, display_name),
                    "ingress": {
                        "content_encoding": "base64",
                        "verified_size_bytes": size_bytes,
                        "verified_sha256": sha256,
                        "content_returned": False,
                        "source_paths_exposed": False,
                        "read_capability_id": "artifacts.read",
                        "content_capability_id": "artifacts.content",
                    },
                }
            if action in {"preview", "apply"}:
                allowed = {
                    "action",
                    "project",
                    "expected_revision",
                    "expected_change_token",
                    "command",
                    "command_id",
                    "idempotency_key",
                }
                _fields(payload, allowed)
                command = payload.get("command")
                if not isinstance(command, Mapping):
                    raise ApplicationServiceError(
                        "vme.invalid_request", "command must be an object"
                    )
                transform = _timeline_transform(command, authority.artifacts)
                if action == "preview":
                    return authority.preview(payload=payload, transform=transform)
                return authority.execute(
                    capability_id="vme.timeline",
                    owner_id=context.principal.principal_id,
                    payload=payload,
                    transform=transform,
                    event_type="vme.timeline.changed",
                )
            if action == "events":
                _fields(
                    payload,
                    {"action", "project", "after_cursor", "limit", "generation"},
                )
                after = payload.get("after_cursor", 0)
                limit = payload.get("limit", 100)
                if isinstance(after, bool) or not isinstance(after, int) or after < 0:
                    raise ApplicationServiceError(
                        "vme.invalid_request", "after_cursor must be nonnegative"
                    )
                limit = _integer(limit, "limit", minimum=1, maximum=MAX_VME_EVENT_PAGE)
                generation = payload.get("generation")
                if generation is not None:
                    generation = _text(generation, "generation", maximum=128)
                return {
                    "event_page": authority.events(
                        _selector(payload),
                        after_cursor=after,
                        limit=limit,
                        generation=generation,
                    )
                }
            raise ApplicationServiceError(
                "vme.action_unsupported", "VME timeline action is unsupported"
            )
        except ApplicationServiceError:
            raise
        except FileNotFoundError:
            raise ApplicationServiceError(
                "vme.project_not_found", "VME project was not found", status=404
            ) from None
        except (ProductArtifactError, KeyError) as error:
            note_failure(
                "vme.timeline_artifact_check_failed",
                "A VME timeline request was refused because an artifact check or lookup failed.",
                component="vme_application_services",
                error=error,
                code="vme.artifact_conflict",
                log=getattr(authority, "operation_log", None),
            )
            raise ApplicationServiceError(
                "vme.artifact_conflict", "VME artifact verification failed", status=409
            ) from None
        except VmeProjectConflictError as exc:
            raise ApplicationServiceError(
                "vme.project_conflict", str(exc), status=409
            ) from None
        except (TypeError, ValueError) as exc:
            raise ApplicationServiceError(
                "vme.invalid_request", str(exc), status=400
            ) from None

    def timeline_stream(
        context: ApplicationServiceContext, payload: Mapping[str, Any], emit: Any
    ) -> Mapping[str, Any]:
        page = timeline_handle(context, {**dict(payload), "action": "events"})[
            "event_page"
        ]
        delivered = 0
        replacement = page["replacement_snapshot"]
        if replacement is not None:
            if emit(
                ApplicationServiceStreamEvent(
                    1, "vme.project.snapshot_replaced", replacement
                )
            ):
                delivered = 1
        else:
            for sequence, event in enumerate(page["events"], 1):
                if context.cancelled() or context.deadline_expired():
                    break
                if not emit(
                    ApplicationServiceStreamEvent(sequence, "vme.project.event", event)
                ):
                    break
                delivered = sequence
        return {
            "generation": page["generation"],
            "next_cursor": page["next_cursor"],
            "has_more": page["has_more"],
            "delivered_events": delivered,
        }

    def status(capability_id: str) -> ApplicationCapabilityStatus:
        return ApplicationCapabilityStatus(
            capability_id,
            "available",
            "ready",
            "qualified_with_limits",
            True,
            reason=(
                "Typed project/media/timeline editing and the AR production FFmpeg compiler "
                "are qualified; deferred donor-only effects fail closed"
            ),
        )

    return (
        ApplicationServiceBinding(
            "vme.projects",
            project_handle,
            lambda: status("vme.projects"),
            timeline_stream,
            actions=VME_PROJECT_ACTIONS,
        ),
        ApplicationServiceBinding(
            "vme.timeline",
            timeline_handle,
            lambda: status("vme.timeline"),
            timeline_stream,
            actions=VME_TIMELINE_ACTIONS,
        ),
        ApplicationServiceBinding(
            "vme.media_upload",
            media_upload_handle,
            lambda: status("vme.media_upload"),
            actions=VME_MEDIA_UPLOAD_ACTIONS,
        ),
    )


# The actions handle() handles, stated once: its own first refusal and the tool check before an approval card (through
# the service binding's actions) both read this set; test_service_actions_before_card keeps it equal to the dispatcher.
VME_RENDER_ACTIONS = frozenset({
    "analyze", "cancel", "capabilities", "events", "operation", "probe_encoders", "recover", "submit",
})


def build_vme_render_application_service_binding(
    runtime: VmeProjectRenderRuntime,
    *, fabric=None, completion_delivery=None,
) -> ApplicationServiceBinding:
    """Expose actual project-to-FFmpeg rendering on the unified VME route."""

    if not isinstance(runtime, VmeProjectRenderRuntime):
        raise TypeError("runtime must be VmeProjectRenderRuntime")

    def owner(context, operation_id, *, control=False):
        actor = context.principal.principal_id
        if fabric is None:
            return actor
        saved_owner = runtime.operations.owner_id(operation_id)
        if actor == saved_owner:
            return actor
        # Match production access: only an authenticated human with explicit
        # capsule grants can inspect/control model-owned work. A model cannot
        # borrow another model's identity, and user-owned jobs stay private.
        if (not context.principal.authenticated or actor.startswith("capsule/")
                or not saved_owner.startswith("capsule/")):
            raise KeyError("VME render operation was not found")
        permissions = ("read_content", "control_lifecycle") if control else ("read_content",)
        if not all(fabric.capsule_permission_allowed(principal_id=actor,
                capsule_id=saved_owner.removeprefix("capsule/"), permission=permission)
                for permission in permissions):
            raise KeyError("VME render operation was not found")
        return saved_owner

    def expected(
        payload: Mapping[str, Any], selector: Mapping[str, str]
    ) -> tuple[int | None, str | None]:
        revision = payload.get("expected_revision")
        change_token = payload.get("expected_change_token")
        if selector["kind"] == "named":
            if (
                isinstance(revision, bool)
                or not isinstance(revision, int)
                or revision < 1
            ):
                raise ApplicationServiceError(
                    "vme.invalid_request",
                    "expected_revision is required for a named project render",
                )
            if change_token is not None:
                raise ApplicationServiceError(
                    "vme.invalid_request",
                    "named project render does not accept expected_change_token",
                )
            return revision, None
        if not isinstance(change_token, str) or not change_token:
            raise ApplicationServiceError(
                "vme.invalid_request",
                "expected_change_token is required for the current project render",
            )
        if revision is not None:
            raise ApplicationServiceError(
                "vme.invalid_request",
                "current project render does not accept expected_revision",
            )
        return None, change_token

    def integer(
        payload: Mapping[str, Any],
        field: str,
        default: int,
        maximum: int,
        *,
        minimum: int = 0,
    ) -> int:
        value = payload.get(field, default)
        if (
            isinstance(value, bool)
            or not isinstance(value, int)
            or not minimum <= value <= maximum
        ):
            raise ApplicationServiceError(
                "vme.invalid_request", f"{field} is outside its allowed range"
            )
        return value

    def handle(
        context: ApplicationServiceContext, payload: Mapping[str, Any]
    ) -> Mapping[str, Any]:
        try:
            action = _text(payload.get("action"), "action", maximum=32)
            if not isinstance(action, str) or action not in VME_RENDER_ACTIONS:
                raise ApplicationServiceError(
                    "vme.action_unsupported",
                    "VME render action is unsupported. Supported actions: "
                    + ", ".join(sorted(VME_RENDER_ACTIONS)),
                )
            if action == "capabilities":
                _fields(payload, {"action"})
                return {
                    "schema_version": 1,
                    "actions": [
                        "capabilities",
                        "analyze",
                        "submit",
                        "operation",
                        "recover",
                        "cancel",
                        "events",
                        "probe_encoders",
                    ],
                    "runtime": runtime.availability(),
                    "project_to_ffmpeg": True,
                    "generic_finished_media_alias": False,
                    "artifact_identity_required": True,
                    "optimistic_project_revision_required": True,
                    "durable_idempotency": True,
                    "asynchronous_submit": True,
                    "poll_action": "operation",
                    "supports_cancellation": True,
                    "accepts_paths": False,
                    "accepts_ffmpeg_arguments": False,
                    "accepts_filter_expressions": False,
                }
            if action == "probe_encoders":
                _fields(payload, {"action"})
                return runtime.probe_encoders(context.effective_cancellation)
            if action == "analyze":
                _fields(
                    payload,
                    {
                        "action",
                        "project",
                        "expected_revision",
                        "expected_change_token",
                    },
                )
                selector = _selector(payload)
                revision, change_token = expected(payload, selector)
                result = runtime.analyze(
                    selector,
                    expected_revision=revision,
                    expected_change_token=change_token,
                    cancel_check=(
                        lambda: context.cancelled() or context.deadline_expired()
                    ),
                )
                _ensure_request_active(context)
                result.pop("project_document", None)
                return result
            if action == "submit":
                _fields(
                    payload,
                    {
                        "action",
                        "project",
                        "expected_revision",
                        "expected_change_token",
                        "operation_id",
                        "idempotency_key",
                    },
                )
                selector = _selector(payload)
                revision, change_token = expected(payload, selector)
                origin = completion_delivery.origin(context) if completion_delivery is not None else None
                operation = runtime.render(
                    selector,
                    expected_revision=revision,
                    expected_change_token=change_token,
                    operation_id=_opaque(
                        payload.get("operation_id"), "operation_id", maximum=160
                    ),
                    owner_id=context.principal.principal_id,
                    idempotency_key=_text(
                        payload.get("idempotency_key"),
                        "idempotency_key",
                        maximum=256,
                    ),
                    request_cancellation=context.effective_cancellation,
                    deadline_monotonic_ns=context.deadline_monotonic_ns,
                    chat_delivery_origin=origin,
                )
                if origin is not None:
                    completion_delivery.track(operation["operation_id"])
                return {"operation": operation}
            if action == "operation":
                _fields(payload, {"action", "operation_id", "wait_seconds"})
                operation_id = _opaque(payload.get("operation_id"), "operation_id", maximum=160)
                wait_seconds = integer(payload, "wait_seconds", 0, 20)
                # Resolve ownership before waiting; waiting never starts, resumes
                # or cancels the native job. Condition waits release its lock.
                operation = runtime.operation(operation_id, owner(context, operation_id))
                if wait_seconds:
                    until = time.monotonic() + wait_seconds
                    while True:
                        _ensure_request_active(context)
                        with runtime._condition:
                            remaining = until - time.monotonic()
                            if (remaining <= 0 or (operation_id not in runtime._active
                                    and operation_id not in runtime._queued)):
                                break
                            runtime._condition.wait(min(.1, remaining))
                    _ensure_request_active(context)
                    # A human's visibility grant may have expired/revoked while
                    # waiting. Recheck before exposing the latest saved result.
                    operation = runtime.operation(operation_id, owner(context, operation_id))
                return {"operation": operation}
            if action == "cancel":
                _fields(payload, {"action", "operation_id"})
                operation_id = _opaque(payload.get("operation_id"), "operation_id", maximum=160)
                return {"operation": runtime.cancel(operation_id, owner(context, operation_id, control=True))}
            if action == "recover":
                _fields(payload, {"action", "operation_id"})
                operation_id = _opaque(payload.get("operation_id"), "operation_id", maximum=160)
                return {
                    "operation": runtime.recover(
                        operation_id,
                        owner(context, operation_id, control=True),
                        request_cancellation=context.effective_cancellation,
                        deadline_monotonic_ns=context.deadline_monotonic_ns,
                    )
                }
            if action == "events":
                _fields(
                    payload,
                    {"action", "operation_id", "after_cursor", "limit", "generation"},
                )
                generation = payload.get("generation")
                if generation is not None:
                    generation = _text(generation, "generation", maximum=128)
                operation_id = _opaque(payload.get("operation_id"), "operation_id", maximum=160)
                page = runtime.operations.events(
                    operation_id,
                    owner(context, operation_id),
                    after_cursor=integer(payload, "after_cursor", 0, 2**63 - 1),
                    limit=integer(payload, "limit", 1000, 10_000, minimum=1),
                    generation=generation,
                )
                return {"event_page": page.as_dict()}
            raise ApplicationServiceError(
                "vme.action_unsupported", "VME render action is unsupported"
            )
        except ApplicationServiceError:
            raise
        except KeyError:
            raise ApplicationServiceError(
                "vme.render_not_found", "VME render operation was not found", status=404
            ) from None
        except VmeRenderCapacity as exc:
            raise ApplicationServiceError(
                "vme.render_capacity_reached", str(exc), status=429
            ) from None
        except (VmeRenderConflict, ProductArtifactConflict) as exc:
            raise ApplicationServiceError(
                "vme.render_conflict", str(exc), status=409
            ) from None
        except (VmeRenderRuntimeError, ProductArtifactError, OSError) as exc:
            _ensure_request_active(context)
            raise ApplicationServiceError(
                "vme.render_failed", str(exc), status=503
            ) from None
        except (TypeError, ValueError, VmeFfmpegCompileError) as exc:
            raise ApplicationServiceError(
                "vme.invalid_request", str(exc), status=400
            ) from None

    def stream(
        context: ApplicationServiceContext, payload: Mapping[str, Any], emit: Any
    ) -> Mapping[str, Any]:
        page = handle(context, {**dict(payload), "action": "events"})["event_page"]
        delivered = 0
        replacement = page["replacement_snapshot"]
        if replacement is not None:
            if emit(
                ApplicationServiceStreamEvent(
                    1, "vme.render.snapshot_replaced", replacement
                )
            ):
                delivered = 1
        else:
            for sequence, event in enumerate(page["events"], 1):
                if context.cancelled() or context.deadline_expired():
                    break
                if not emit(
                    ApplicationServiceStreamEvent(sequence, "vme.render.event", event)
                ):
                    break
                delivered = sequence
        return {
            "generation": page["generation"],
            "next_cursor": page["next_cursor"],
            "has_more": page["has_more"],
            "delivered_events": delivered,
        }

    def status() -> ApplicationCapabilityStatus:
        availability = runtime.availability()
        if availability["available"]:
            return ApplicationCapabilityStatus(
                "vme.render",
                "available",
                "ready",
                "qualified_with_limits",
                True,
                reason=(
                    "Persisted VME projects compile to managed FFmpeg plans and execute "
                    "through H2, containment, and CAS; deferred donor effects fail closed"
                ),
            )
        return ApplicationCapabilityStatus(
            "vme.render",
            "degraded",
            "blocked",
            "qualified_with_limits",
            False,
            reason="VME project rendering is blocked: "
            + ", ".join(availability["blockers"]),
        )

    return ApplicationServiceBinding("vme.render", handle, status, stream, actions=VME_RENDER_ACTIONS)


__all__ = [
    "MAX_VME_COMMAND_BYTES",
    "MAX_VME_EVENT_BYTES",
    "MAX_VME_EVENT_PAGE",
    "MAX_VME_INLINE_MEDIA_BYTES",
    "VME_INLINE_MEDIA_TYPES",
    "VME_APPLICATION_STORE_SCHEMA_VERSION",
    "VME_TIMELINE_COMMAND_SCHEMA_VERSION",
    "VmeApplicationAuthority",
    "build_vme_application_service_bindings",
    "build_vme_render_application_service_binding",
]
