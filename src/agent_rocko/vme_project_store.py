"""Agent Rocko-owned VME project persistence.

This is the first Linux-native Video Maker Editor transfer slice.  It keeps
the donor's ``vme.project`` version-1 envelope, current/named project model,
optimistic concurrency, and bounded atomic persistence without importing the
donor bridge, runtime layout, or listener.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import secrets
import shutil
import stat
import tempfile
import threading
from bisect import bisect_right
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from vme_core.audio_beat_attachments import validate_audio_track_beat_members
from .vme_track_mix import validate_track_mix

from .bounded_json import BoundedJsonError, loads_bounded_json, read_bounded_bytes
from .log_failure_note import note_failure


VME_PROJECT_SCHEMA = "vme.project"
VME_PROJECT_VERSION = 1
VME_RENDER_CONTRACT = "vme.render-contract/2"
MAX_VME_PROJECT_BYTES = 8 * 1024 * 1024
MAX_VME_PROJECTS = 256
VME_PROJECT_BACKUPS = 3
VME_PROJECT_INVENTORY_SCHEMA = "agent-rocko.vme-project-inventory"
VME_PROJECT_INVENTORY_VERSION = 2
MAX_VME_PROJECT_INVENTORY_BYTES = 1024 * 1024
MAX_VME_PROJECT_INVENTORY_PAGE = 100
MAX_VME_MEDIA_ITEMS = 10_000
MAX_VME_CLIPS = 10_000
MAX_VME_TRACKS = 201
MAX_VME_TRANSITIONS = 10_000
MAX_VME_DURATION_SECONDS = 24 * 60 * 60
MAX_VME_ANALYZED_BEAT_ATTACHMENTS = 16

_SAFE_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._ -]{0,95}$")
_ENTITY_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,95}$")
_ARTIFACT_ID = re.compile(r"^sha256:[0-9a-f]{64}$")
_INVENTORY_ITEM_ID = re.compile(r"^vme-project-hmac:[0-9a-f]{64}$")
_INVENTORY_ITEM_CHANGE_TOKEN = re.compile(
    r"^vme-project-metadata:hmac-sha256:[0-9a-f]{64}$"
)
_INVENTORY_COLLECTION_CHANGE_TOKEN = re.compile(
    r"^vme-inventory:hmac-sha256:[0-9a-f]{64}$"
)
_INVENTORY_CURSOR = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/-]{0,255}$")
_FORBIDDEN_SOURCE_FIELDS = frozenset(
    {
        "path",
        "source_path",
        "source_file",
        "file_path",
        "file",
        "thumb",
        "relative_path",
    }
)
_CLIP_TYPES = frozenset({"video", "image", "audio", "text"})
_TRACK_TYPES = frozenset({"video", "audio", "text"})
_BEAT_ATTACHMENT_FIELDS = frozenset(
    {"beat_map_artifact_id", "processing_receipt_artifact_id"}
)
_BEAT_ATTACHMENT_COMMON_FIELDS = frozenset(
    {
        "id",
        "mode",
        "beat_map_artifact_id",
        "processing_receipt_artifact_id",
        "offset",
    }
)


class VmeProjectConflictError(ValueError):
    """A project changed after the caller's last observed version."""

    def __init__(
        self,
        message: str,
        *,
        current_revision: int,
        current_change_token: str | None = None,
    ) -> None:
        super().__init__(message)
        self.current_revision = current_revision
        self.current_change_token = current_change_token


@dataclass(frozen=True)
class VmeProjectInventoryEntry:
    """One private-name-free row from the durable VME inventory index."""

    item_id: str
    project_kind: str
    state: str
    revision: int
    size_bytes: int | None
    modified_at_ns: int | None
    recovered: bool
    change_token: str

    def __post_init__(self) -> None:
        if (
            not isinstance(self.item_id, str)
            or _INVENTORY_ITEM_ID.fullmatch(self.item_id) is None
        ):
            raise ValueError("VME inventory item_id is invalid")
        if self.project_kind not in {"current", "named"}:
            raise ValueError("VME inventory project_kind is invalid")
        if self.state not in {"available", "unavailable"}:
            raise ValueError("VME inventory state is invalid")
        if (
            isinstance(self.revision, bool)
            or not isinstance(self.revision, int)
            or self.revision < 0
        ):
            raise ValueError("VME inventory revision is invalid")
        if not isinstance(self.recovered, bool):
            raise TypeError("VME inventory recovered flag must be boolean")
        if (
            not isinstance(self.change_token, str)
            or _INVENTORY_ITEM_CHANGE_TOKEN.fullmatch(self.change_token) is None
        ):
            raise ValueError("VME inventory item change token is invalid")
        if self.state == "available":
            if (
                isinstance(self.size_bytes, bool)
                or not isinstance(self.size_bytes, int)
                or self.size_bytes < 1
                or isinstance(self.modified_at_ns, bool)
                or not isinstance(self.modified_at_ns, int)
                or self.modified_at_ns < 1
            ):
                raise ValueError("available VME inventory metadata is invalid")
        elif (
            self.revision != 0
            or self.size_bytes is not None
            or self.modified_at_ns is not None
            or self.recovered
        ):
            raise ValueError("unavailable VME inventory metadata must be empty")


@dataclass(frozen=True)
class VmeProjectInventoryPage:
    """One bounded keyset page plus a source-native collection coordinate."""

    revision: int
    change_token: str
    after_item_id: str | None
    next_item_id: str | None
    requested_limit: int
    projects: tuple[VmeProjectInventoryEntry, ...]
    has_more: bool
    truncated: bool
    unavailable_count: int

    def __post_init__(self) -> None:
        if (
            isinstance(self.revision, bool)
            or not isinstance(self.revision, int)
            or self.revision < 1
        ):
            raise ValueError("VME inventory collection revision is invalid")
        if (
            not isinstance(self.change_token, str)
            or _INVENTORY_COLLECTION_CHANGE_TOKEN.fullmatch(self.change_token) is None
        ):
            raise ValueError("VME inventory collection token is invalid")
        for field in ("after_item_id", "next_item_id"):
            value = getattr(self, field)
            if value is not None and (
                not isinstance(value, str) or _INVENTORY_CURSOR.fullmatch(value) is None
            ):
                raise ValueError(f"{field} is invalid")
        if (
            isinstance(self.requested_limit, bool)
            or not isinstance(self.requested_limit, int)
            or not 1 <= self.requested_limit <= MAX_VME_PROJECT_INVENTORY_PAGE
        ):
            raise ValueError("VME inventory requested_limit is invalid")
        projects = tuple(self.projects)
        if any(not isinstance(item, VmeProjectInventoryEntry) for item in projects):
            raise TypeError("VME inventory page entries are invalid")
        item_ids = tuple(item.item_id for item in projects)
        if item_ids != tuple(sorted(set(item_ids))):
            raise ValueError("VME inventory page must be unique and sorted")
        if len(projects) > self.requested_limit:
            raise ValueError("VME inventory page exceeds its limit")
        object.__setattr__(self, "projects", projects)
        expected_next = projects[-1].item_id if projects else self.after_item_id
        if self.next_item_id != expected_next:
            raise ValueError("VME inventory page cursor is not its page tail")
        if not isinstance(self.has_more, bool) or not isinstance(self.truncated, bool):
            raise TypeError("VME inventory page flags must be boolean")
        if (
            isinstance(self.unavailable_count, bool)
            or not isinstance(self.unavailable_count, int)
            or not 0 <= self.unavailable_count <= MAX_VME_PROJECTS + 1
        ):
            raise ValueError("VME inventory unavailable_count is invalid")


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def empty_vme_project() -> dict[str, Any]:
    """Return the dependency-free VME project-v1 starting point."""

    return {
        "schema": VME_PROJECT_SCHEMA,
        "version": VME_PROJECT_VERSION,
        "revision": 0,
        "updated_at": _utc_now(),
        "output": {
            "width": 1920,
            "height": 1080,
            "fps": 30,
            "filename": "video.mp4",
            "fit_mode": "auto",
            "acceleration": "auto",
            "gpu_index": "auto",
            "threads": 0,
        },
        "media_bin": [],
        "timeline": {
            "clips": [],
            "transitions": [],
            "transition_pairs": [],
            "render_contract": VME_RENDER_CONTRACT,
            "tracks": [
                {"track": 0, "type": "video", "name": "Video"},
                {"track": 1, "type": "audio", "name": "Audio"},
                {"track": 2, "type": "text", "name": "Text"},
            ],
            "background": {
                "color": "#000000",
                "opacity": 0.0,
                "pattern": "none",
                "pattern_opacity": 0.2,
                "grain": 0.0,
                "animation": "none",
                "speed": 0.35,
                "patterns": [],
            },
            "intro": {"type": "cut", "duration": 0.5},
            "outro": {"type": "cut", "duration": 0.5},
        },
    }


VME_PROJECT_FOUNDATION_SCHEMA: dict[str, Any] = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "$id": "https://agent-rocko.local/contracts/vme-project-foundation.schema.json",
    "title": "Agent Rocko VME project persistence envelope",
    "description": (
        "The AR-owned vme.project/1 envelope with immutable artifact media "
        "identity and typed timeline semantics. Advanced effect rendering is "
        "qualified independently."
    ),
    "type": "object",
    "required": ["schema", "version", "revision", "output", "media_bin", "timeline"],
    "properties": {
        "schema": {"const": VME_PROJECT_SCHEMA},
        "version": {"const": VME_PROJECT_VERSION},
        "revision": {"type": "integer", "minimum": 0},
        "name": {"type": "string", "minLength": 1, "maxLength": 96},
        "updated_at": {"type": "string", "format": "date-time"},
        "output": {"type": "object"},
        "media_bin": {
            "type": "array",
            "maxItems": MAX_VME_MEDIA_ITEMS,
            "items": {
                "type": "object",
                "required": [
                    "media_id",
                    "artifact_id",
                    "media_type",
                    "size_bytes",
                    "sha256",
                ],
            },
        },
        "timeline": {
            "type": "object",
            "required": ["clips", "tracks", "transitions", "transition_pairs"],
            "properties": {
                "clips": {"type": "array", "maxItems": MAX_VME_CLIPS},
                "tracks": {"type": "array", "maxItems": MAX_VME_TRACKS},
                "transitions": {"type": "array", "maxItems": MAX_VME_TRANSITIONS},
                "transition_pairs": {"type": "array", "maxItems": MAX_VME_TRANSITIONS},
                "beat_sources": {
                    "description": (
                        "Legacy unbound beat sources or a mixed array containing "
                        "at most 16 strict analyzed-artifact attachments."
                    ),
                    "oneOf": [
                        {"$ref": "#/$defs/legacy_unbound_beat_sources"},
                        {
                            "$ref": (
                                "#/$defs/bound_analyzed_beat_source_array"
                            )
                        },
                    ],
                },
                "render_contract": {"const": VME_RENDER_CONTRACT},
            },
        },
    },
    "additionalProperties": True,
    "$defs": {
        "entity_id": {
            "type": "string",
            "pattern": r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,95}$",
        },
        "artifact_id": {
            "type": "string",
            "pattern": r"^sha256:[0-9a-f]{64}$",
        },
        "analyzed_beat_attachment_marker": {
            "type": "object",
            "anyOf": [
                {"required": ["beat_map_artifact_id"]},
                {"required": ["processing_receipt_artifact_id"]},
                {"required": ["mode", "attachments"], "properties": {"mode": {"const": "audio_track"}}},
            ],
        },
        "legacy_unbound_beat_source": {
            "description": (
                "A legacy beat source without immutable analyzed-artifact "
                "bindings."
            ),
            "not": {"$ref": "#/$defs/analyzed_beat_attachment_marker"},
        },
        "bound_analyzed_beat_attachment": {
            "description": (
                "A strict timeline-level binding to an immutable beat map and "
                "its processing receipt."
            ),
            "oneOf": [
                {
                    "type": "object",
                    "required": ["id", "mode", "audio_track", "attachments"],
                    "properties": {
                        "id": {"$ref": "#/$defs/entity_id"},
                        "mode": {"const": "audio_track"},
                        "audio_track": {"type": "integer", "minimum": 0, "maximum": 200},
                        "offset": {"type": "number", "minimum": -3600, "maximum": MAX_VME_DURATION_SECONDS},
                        "attachments": {
                            "type": "array", "maxItems": MAX_VME_ANALYZED_BEAT_ATTACHMENTS,
                            "items": {
                                "type": "object",
                                "required": ["audio_clip_id", "beat_map_artifact_id", "processing_receipt_artifact_id"],
                                "properties": {
                                    "audio_clip_id": {"$ref": "#/$defs/entity_id"},
                                    "beat_map_artifact_id": {"$ref": "#/$defs/artifact_id"},
                                    "processing_receipt_artifact_id": {"$ref": "#/$defs/artifact_id"},
                                },
                                "additionalProperties": False,
                            },
                        },
                    },
                    "additionalProperties": False,
                },
                {
                    "type": "object",
                    "required": [
                        "id",
                        "mode",
                        "audio_clip_id",
                        "beat_map_artifact_id",
                        "processing_receipt_artifact_id",
                    ],
                    "properties": {
                        "id": {"$ref": "#/$defs/entity_id"},
                        "mode": {"const": "audio_clip"},
                        "audio_clip_id": {"$ref": "#/$defs/entity_id"},
                        "beat_map_artifact_id": {
                            "$ref": "#/$defs/artifact_id"
                        },
                        "processing_receipt_artifact_id": {
                            "$ref": "#/$defs/artifact_id"
                        },
                        "offset": {
                            "type": "number",
                            "minimum": -3_600,
                            "maximum": MAX_VME_DURATION_SECONDS,
                        },
                    },
                    "additionalProperties": False,
                },
                {
                    "type": "object",
                    "required": [
                        "id",
                        "mode",
                        "audio_track",
                        "beat_map_artifact_id",
                        "processing_receipt_artifact_id",
                    ],
                    "properties": {
                        "id": {"$ref": "#/$defs/entity_id"},
                        "mode": {"const": "audio_track"},
                        "audio_track": {
                            "type": "integer",
                            "minimum": 0,
                            "maximum": 200,
                        },
                        "beat_map_artifact_id": {
                            "$ref": "#/$defs/artifact_id"
                        },
                        "processing_receipt_artifact_id": {
                            "$ref": "#/$defs/artifact_id"
                        },
                        "offset": {
                            "type": "number",
                            "minimum": -3_600,
                            "maximum": MAX_VME_DURATION_SECONDS,
                        },
                    },
                    "additionalProperties": False,
                },
            ],
        },
        "bound_analyzed_beat_source_array": {
            "type": "array",
            "items": {
                "oneOf": [
                    {"$ref": "#/$defs/legacy_unbound_beat_source"},
                    {"$ref": "#/$defs/bound_analyzed_beat_attachment"},
                ]
            },
            "contains": {"$ref": "#/$defs/bound_analyzed_beat_attachment"},
            "minContains": 1,
            "maxContains": MAX_VME_ANALYZED_BEAT_ATTACHMENTS,
        },
        "legacy_unbound_beat_sources": {
            "description": (
                "A legacy beat-source value containing no analyzed-artifact "
                "binding fields."
            ),
            "not": {
                "anyOf": [
                    {"$ref": "#/$defs/analyzed_beat_attachment_marker"},
                    {
                        "type": "array",
                        "contains": {
                            "$ref": "#/$defs/analyzed_beat_attachment_marker"
                        },
                    },
                ]
            },
        },
    },
}


def _json_bytes(value: Mapping[str, Any]) -> bytes:
    try:
        encoded = json.dumps(
            value,
            ensure_ascii=False,
            separators=(",", ":"),
            allow_nan=False,
        ).encode("utf-8")
    except (RecursionError, TypeError, ValueError) as exc:
        raise ValueError("project must contain bounded JSON values") from exc
    if len(encoded) > MAX_VME_PROJECT_BYTES:
        raise ValueError("project exceeds the 8 MiB persistence limit")
    return encoded


def _bounded_entity_id(value: Any, field: str) -> str:
    if not isinstance(value, str) or _ENTITY_ID.fullmatch(value) is None:
        raise ValueError(f"{field} must be a bounded opaque identifier")
    return value


def _finite_number(
    value: Any,
    field: str,
    *,
    minimum: float,
    maximum: float,
    required: bool = False,
) -> float | None:
    if value is None and not required:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{field} must be a number")
    try:
        number = float(value)
    except OverflowError as exc:
        raise ValueError(f"{field} is outside its allowed range") from exc
    if not minimum <= number <= maximum:
        raise ValueError(f"{field} is outside its allowed range")
    return number


def _reject_private_source_fields(value: Any, location: str = "project") -> None:
    if isinstance(value, Mapping):
        for raw_key, item in value.items():
            key = str(raw_key)
            if key.casefold() in _FORBIDDEN_SOURCE_FIELDS:
                raise ValueError(
                    f"{location}.{key} is forbidden; use an Agent Rocko artifact identity"
                )
            _reject_private_source_fields(item, f"{location}.{key}")
    elif isinstance(value, list):
        for index, item in enumerate(value):
            _reject_private_source_fields(item, f"{location}[{index}]")


def _validate_output(output: Mapping[str, Any]) -> None:
    width = output.get("width")
    height = output.get("height")
    if (
        isinstance(width, bool)
        or not isinstance(width, int)
        or not 16 <= width <= 16_384
    ):
        raise ValueError("project output.width must be between 16 and 16384")
    if (
        isinstance(height, bool)
        or not isinstance(height, int)
        or not 16 <= height <= 16_384
    ):
        raise ValueError("project output.height must be between 16 and 16384")
    _finite_number(
        output.get("fps"), "project output.fps", minimum=0.1, maximum=240, required=True
    )
    filename = output.get("filename")
    if (
        not isinstance(filename, str)
        or not filename
        or len(filename) > 255
        or Path(filename).name != filename
        or filename in {".", ".."}
    ):
        raise ValueError("project output.filename must be a safe basename")


def _validate_media_bin(value: Any) -> dict[str, Mapping[str, Any]]:
    if not isinstance(value, list) or len(value) > MAX_VME_MEDIA_ITEMS:
        raise ValueError("project media_bin must be a bounded array")
    media: dict[str, Mapping[str, Any]] = {}
    for index, item in enumerate(value):
        if not isinstance(item, Mapping):
            raise ValueError(f"project media_bin[{index}] must be an object")
        media_id = _bounded_entity_id(
            item.get("media_id"), f"media_bin[{index}].media_id"
        )
        artifact_id = item.get("artifact_id")
        if (
            not isinstance(artifact_id, str)
            or _ARTIFACT_ID.fullmatch(artifact_id) is None
        ):
            raise ValueError(
                f"media_bin[{index}].artifact_id must be a SHA-256 artifact identity"
            )
        sha256 = item.get("sha256")
        if sha256 != artifact_id.removeprefix("sha256:"):
            raise ValueError(f"media_bin[{index}] artifact_id and sha256 disagree")
        media_type = item.get("media_type")
        if (
            not isinstance(media_type, str)
            or not media_type
            or len(media_type) > 255
            or "/" not in media_type
        ):
            raise ValueError(f"media_bin[{index}].media_type must be a MIME type")
        size = item.get("size_bytes")
        if isinstance(size, bool) or not isinstance(size, int) or size < 1:
            raise ValueError(f"media_bin[{index}].size_bytes must be positive")
        if media_id in media:
            raise ValueError("project media_bin media_id values must be unique")
        media[media_id] = item
    return media


def _require_artifact_id(value: Any, field: str) -> str:
    if not isinstance(value, str) or _ARTIFACT_ID.fullmatch(value) is None:
        raise ValueError(f"{field} must be a SHA-256 artifact identity")
    return value


def _concrete_audio_clips(
    clips: list[Any], media: Mapping[str, Mapping[str, Any]]
) -> tuple[dict[str, Mapping[str, Any]], dict[int, list[Mapping[str, Any]]]]:
    by_id: dict[str, Mapping[str, Any]] = {}
    by_track: dict[int, list[Mapping[str, Any]]] = {}
    for clip in clips:
        if (
            not isinstance(clip, Mapping)
            or clip.get("type") != "audio"
            or clip.get("placeholder") is not None
        ):
            continue
        media_id = clip.get("media_id")
        media_entry = media.get(media_id) if isinstance(media_id, str) else None
        if media_entry is None or not str(media_entry.get("media_type", "")).startswith(
            "audio/"
        ):
            continue
        clip_id = clip.get("id")
        track = clip.get("track")
        if not isinstance(clip_id, str) or isinstance(track, bool) or not isinstance(
            track, int
        ):
            continue
        by_id[clip_id] = clip
        by_track.setdefault(track, []).append(clip)
    return by_id, by_track


def _validate_bound_beat_source(
    source: Mapping[str, Any],
    *,
    field: str,
    timeline_level: bool,
    concrete_by_id: Mapping[str, Mapping[str, Any]],
    concrete_by_track: Mapping[int, list[Mapping[str, Any]]],
    track_types: Mapping[int, str],
    bound_source_ids: set[str],
) -> bool:
    attachment_fields = set(source).intersection(_BEAT_ATTACHMENT_FIELDS)
    if not attachment_fields:
        return False
    if attachment_fields != set(_BEAT_ATTACHMENT_FIELDS):
        raise ValueError(
            f"{field} must bind both beat_map_artifact_id and "
            "processing_receipt_artifact_id"
        )
    if not timeline_level:
        raise ValueError(f"{field} analyzed beat attachments must be timeline-level")

    source_id = _bounded_entity_id(source.get("id"), f"{field}.id")
    if source_id in bound_source_ids:
        raise ValueError("analyzed beat attachment source ids must be unique")
    bound_source_ids.add(source_id)

    mode = source.get("mode")
    if mode not in {"audio_clip", "audio_track"}:
        raise ValueError(f"{field}.mode must be audio_clip or audio_track")
    selector_field = "audio_clip_id" if mode == "audio_clip" else "audio_track"
    allowed = _BEAT_ATTACHMENT_COMMON_FIELDS | {selector_field}
    unexpected = sorted(set(source) - allowed)
    if unexpected:
        raise ValueError(
            f"{field} analyzed attachment contains unsupported fields: "
            + ", ".join(unexpected)
        )
    required = {
        "id",
        "mode",
        selector_field,
        "beat_map_artifact_id",
        "processing_receipt_artifact_id",
    }
    missing = sorted(required - set(source))
    if missing:
        raise ValueError(
            f"{field} analyzed attachment is missing fields: " + ", ".join(missing)
        )
    _require_artifact_id(
        source.get("beat_map_artifact_id"), f"{field}.beat_map_artifact_id"
    )
    _require_artifact_id(
        source.get("processing_receipt_artifact_id"),
        f"{field}.processing_receipt_artifact_id",
    )
    if "offset" in source:
        _finite_number(
            source["offset"],
            f"{field}.offset",
            minimum=-3_600,
            maximum=MAX_VME_DURATION_SECONDS,
            required=True,
        )

    if mode == "audio_clip":
        clip_id = _bounded_entity_id(
            source.get("audio_clip_id"), f"{field}.audio_clip_id"
        )
        if clip_id not in concrete_by_id:
            raise ValueError(
                f"{field}.audio_clip_id must resolve to one concrete audio clip"
            )
        return True

    track = source.get("audio_track")
    if (
        isinstance(track, bool)
        or not isinstance(track, int)
        or not 0 <= track <= 200
        or track_types.get(track) != "audio"
    ):
        raise ValueError(f"{field}.audio_track must identify one audio track")
    if len(concrete_by_track.get(track, ())) != 1:
        raise ValueError(
            f"{field}.audio_track must contain exactly one concrete audio clip"
        )
    return True


def _validate_analyzed_beat_attachments(
    project: Mapping[str, Any],
    timeline: Mapping[str, Any],
    media: Mapping[str, Mapping[str, Any]],
    *,
    clips: list[Any],
    track_types: Mapping[int, str],
) -> None:
    concrete_by_id, concrete_by_track = _concrete_audio_clips(clips, media)
    bound_source_ids: set[str] = set()
    bound_count = 0

    containers: list[tuple[str, Mapping[str, Any], bool]] = [
        ("timeline", timeline, True)
    ]

    def collect_nested(value: Any, location: str) -> None:
        if isinstance(value, Mapping):
            if value is not timeline and "beat_sources" in value:
                containers.append((location, value, False))
            for raw_key, item in value.items():
                key = str(raw_key)
                if key in {"agent_rocko_authority", "beat_sources"}:
                    continue
                collect_nested(item, f"{location}.{key}")
        elif isinstance(value, list):
            for index, item in enumerate(value):
                collect_nested(item, f"{location}[{index}]")

    collect_nested(project, "project")

    for location, container, timeline_level in containers:
        sources = container.get("beat_sources")
        if sources is None:
            continue
        if not isinstance(sources, list):
            if isinstance(sources, Mapping) and set(sources).intersection(
                _BEAT_ATTACHMENT_FIELDS
            ):
                raise ValueError(f"{location}.beat_sources must be a bounded array")
            # Preserve legacy unbound donor documents. Their unsupported
            # runtime semantics remain fail-closed in the render compiler.
            continue
        for index, source in enumerate(sources):
            if not isinstance(source, Mapping):
                continue
            if source.get("mode") == "audio_track" and "attachments" in source:
                if not timeline_level:
                    raise ValueError("analyzed beat attachments must be timeline-level")
                members = validate_audio_track_beat_members(source, timeline)
                source_id = str(source["id"])
                if source_id in bound_source_ids:
                    raise ValueError("analyzed beat attachment source ids must be unique")
                bound_source_ids.add(source_id)
                bound_count += len(members)
                if (bound_count > MAX_VME_ANALYZED_BEAT_ATTACHMENTS
                    or len(bound_source_ids) > MAX_VME_ANALYZED_BEAT_ATTACHMENTS):
                    raise ValueError("analyzed beat attachment count exceeds its bound")
                continue
            if _validate_bound_beat_source(
                source,
                field=f"{location}.beat_sources[{index}]",
                timeline_level=timeline_level,
                concrete_by_id=concrete_by_id,
                concrete_by_track=concrete_by_track,
                track_types=track_types,
                bound_source_ids=bound_source_ids,
            ):
                bound_count += 1
                if (bound_count > MAX_VME_ANALYZED_BEAT_ATTACHMENTS
                    or len(bound_source_ids) > MAX_VME_ANALYZED_BEAT_ATTACHMENTS):
                    raise ValueError(
                        "analyzed beat attachment count exceeds its bound"
                    )


def _validate_timeline(
    project: Mapping[str, Any],
    timeline: Mapping[str, Any],
    media: Mapping[str, Mapping[str, Any]],
) -> None:
    tracks = timeline.get("tracks")
    clips = timeline.get("clips")
    transitions = timeline.get("transitions")
    transition_pairs = timeline.get("transition_pairs")
    if not isinstance(tracks, list) or len(tracks) > MAX_VME_TRACKS:
        raise ValueError("project timeline.tracks must be a bounded array")
    if not isinstance(clips, list) or len(clips) > MAX_VME_CLIPS:
        raise ValueError("project timeline.clips must be a bounded array")
    for field, items in (
        ("transitions", transitions),
        ("transition_pairs", transition_pairs),
    ):
        if not isinstance(items, list) or len(items) > MAX_VME_TRANSITIONS:
            raise ValueError(f"project timeline.{field} must be a bounded array")

    track_types: dict[int, str] = {}
    for index, track in enumerate(tracks):
        if not isinstance(track, Mapping):
            raise ValueError(f"timeline.tracks[{index}] must be an object")
        track_id = track.get("track")
        if (
            isinstance(track_id, bool)
            or not isinstance(track_id, int)
            or not 0 <= track_id <= 200
        ):
            raise ValueError(
                f"timeline.tracks[{index}].track must be between 0 and 200"
            )
        track_type = track.get("type")
        if track_type not in _TRACK_TYPES:
            raise ValueError(f"timeline.tracks[{index}].type is unsupported")
        if track_id in track_types:
            raise ValueError("project timeline track numbers must be unique")
        validate_track_mix(track, f"timeline.tracks[{index}]")
        track_types[track_id] = str(track_type)

    clip_ids: set[str] = set()
    for index, clip in enumerate(clips):
        if not isinstance(clip, Mapping):
            raise ValueError(f"timeline.clips[{index}] must be an object")
        clip_id = _bounded_entity_id(clip.get("id"), f"timeline.clips[{index}].id")
        if clip_id in clip_ids:
            raise ValueError("project timeline clip ids must be unique")
        clip_ids.add(clip_id)
        clip_type = clip.get("type")
        if clip_type not in _CLIP_TYPES:
            raise ValueError(f"timeline.clips[{index}].type is unsupported")
        track_id = clip.get("track")
        if (
            isinstance(track_id, bool)
            or not isinstance(track_id, int)
            or track_id not in track_types
        ):
            raise ValueError(
                f"timeline.clips[{index}].track does not identify a project track"
            )
        if track_types[track_id] != clip_type and not (
            clip_type == "image" and track_types[track_id] == "video"
        ):
            raise ValueError(f"timeline.clips[{index}] is on an incompatible track")
        _finite_number(
            clip.get("timeline_start", clip.get("start_at", 0)),
            f"timeline.clips[{index}].timeline_start",
            minimum=0,
            maximum=MAX_VME_DURATION_SECONDS,
            required=True,
        )
        in_time = _finite_number(
            clip.get("in_time", clip.get("start", 0)),
            f"timeline.clips[{index}].in_time",
            minimum=0,
            maximum=MAX_VME_DURATION_SECONDS,
            required=True,
        )
        out_time = _finite_number(
            clip.get("out_time", clip.get("end")),
            f"timeline.clips[{index}].out_time",
            minimum=0,
            maximum=MAX_VME_DURATION_SECONDS,
        )
        if out_time is not None and in_time is not None and out_time <= in_time:
            raise ValueError(f"timeline.clips[{index}].out_time must exceed in_time")
        duration = _finite_number(
            clip.get("duration"),
            f"timeline.clips[{index}].duration",
            minimum=0.001,
            maximum=MAX_VME_DURATION_SECONDS,
        )
        if out_time is None and duration is None:
            raise ValueError(f"timeline.clips[{index}] requires out_time or duration")
        if clip_type == "text":
            text = clip.get("text")
            if not isinstance(text, str) or not text or len(text) > 4000:
                raise ValueError(
                    f"timeline.clips[{index}].text must contain 1 to 4000 characters"
                )
        else:
            media_id = clip.get("media_id")
            if "media_id" in clip and not isinstance(media_id, str):
                raise ValueError(f"timeline.clips[{index}].media_id must be a string")
            placeholder = clip.get("placeholder")
            if media_id not in media and not (
                isinstance(placeholder, Mapping)
                and placeholder.get("state") == "pending"
            ):
                raise ValueError(f"timeline.clips[{index}].media_id is not registered")

    for field, items in (
        ("transitions", transitions),
        ("transition_pairs", transition_pairs),
    ):
        for index, transition in enumerate(items):
            if not isinstance(transition, Mapping):
                raise ValueError(f"timeline.{field}[{index}] must be an object")
            for key in ("from_clip_id", "to_clip_id"):
                target = transition.get(key)
                if target is not None and target not in clip_ids:
                    raise ValueError(f"timeline.{field}[{index}].{key} is unknown")
            if "duration" in transition:
                _finite_number(
                    transition["duration"],
                    f"timeline.{field}[{index}].duration",
                    minimum=0,
                    maximum=60,
                    required=True,
                )

    _validate_analyzed_beat_attachments(
        project,
        timeline,
        media,
        clips=clips,
        track_types=track_types,
    )


def _validated_project(value: Any) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        raise ValueError("project must be an object")
    encoded = _json_bytes(value)
    try:
        project = loads_bounded_json(encoded, max_bytes=MAX_VME_PROJECT_BYTES)
    except (BoundedJsonError, UnicodeError, json.JSONDecodeError) as exc:
        raise ValueError("project is not valid bounded JSON") from exc
    if project.get("schema") != VME_PROJECT_SCHEMA:
        raise ValueError(f"project schema must be {VME_PROJECT_SCHEMA}")
    version = project.get("version")
    if isinstance(version, bool) or version != VME_PROJECT_VERSION:
        raise ValueError(f"project version must be {VME_PROJECT_VERSION}")
    revision = project.get("revision")
    if isinstance(revision, bool) or not isinstance(revision, int) or revision < 0:
        raise ValueError("project revision must be a non-negative integer")
    output = project.get("output")
    media_bin = project.get("media_bin")
    timeline = project.get("timeline")
    if not isinstance(output, dict) or not isinstance(timeline, dict):
        raise ValueError("project output and timeline must be objects")
    render_contract = timeline.get("render_contract")
    if render_contract not in (None, VME_RENDER_CONTRACT):
        raise ValueError(f"project render contract must be {VME_RENDER_CONTRACT}")
    _reject_private_source_fields(project)
    donor = project.get("donor_import")
    if donor is not None:
        if (not isinstance(donor, dict) or set(donor) != {"original_artifact_id", "source_sha256"}
                or not isinstance(donor.get("source_sha256"), str)
                or not re.fullmatch(r"[0-9a-f]{64}", donor["source_sha256"])
                or donor.get("original_artifact_id") != "sha256:" + donor["source_sha256"]):
            raise ValueError("Donor import must identify its exact archived original JSON")
    _validate_output(output)
    media = _validate_media_bin(media_bin)
    _validate_timeline(project, timeline, media)
    return project


def _prepare_project(
    value: Any,
    *,
    revision: int,
    name: str | None = None,
) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        raise ValueError("project must be an object")
    project = dict(value)
    project.setdefault("schema", VME_PROJECT_SCHEMA)
    project.setdefault("version", VME_PROJECT_VERSION)
    project.setdefault("output", empty_vme_project()["output"])
    project.setdefault("media_bin", empty_vme_project()["media_bin"])
    project.setdefault("timeline", empty_vme_project()["timeline"])
    project["revision"] = revision
    project["updated_at"] = _utc_now()
    if name is not None:
        project["name"] = name
    return _validated_project(project)


def _sanitize_name(value: Any) -> str:
    name = str(value or "").strip()
    if name in {"", ".", ".."} or not _SAFE_NAME.fullmatch(name):
        raise ValueError("project name contains unsupported characters")
    return name


def _backup_path(path: Path, index: int) -> Path:
    return path.with_name(f"{path.name}.bak.{index}")


def _fsync_directory(path: Path) -> None:
    if os.name == "nt":
        return
    descriptor = os.open(path, os.O_RDONLY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def _inventory_json_bytes(value: Mapping[str, Any]) -> bytes:
    try:
        encoded = json.dumps(
            value,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        ).encode("utf-8")
    except (RecursionError, TypeError, ValueError) as exc:
        raise ValueError("VME inventory index must contain bounded JSON") from exc
    if len(encoded) > MAX_VME_PROJECT_INVENTORY_BYTES:
        raise ValueError("VME inventory index exceeds its persistence bound")
    return encoded


def _bounded_inventory_name(value: Any) -> str:
    if (
        not isinstance(value, str)
        or not value
        or len(value.encode("utf-8")) > 512
        or any(character in value for character in "\r\n\0/\\")
    ):
        raise ValueError("VME inventory source name is invalid")
    return value


def _keyed_inventory_token(
    namespace: bytes, prefix: str, value: Mapping[str, Any]
) -> str:
    if not isinstance(namespace, bytes) or len(namespace) != 32:
        raise ValueError("VME inventory namespace is invalid")
    digest = hmac.new(
        namespace, _inventory_json_bytes(value), hashlib.sha256
    ).hexdigest()
    return f"{prefix}:hmac-sha256:{digest}"


def _inventory_item_id(namespace: bytes, kind: str, name: str) -> str:
    if kind not in {"current", "named"}:
        raise ValueError("VME inventory project kind is invalid")
    bounded_name = _bounded_inventory_name(name)
    digest = hmac.new(
        namespace,
        f"agent-rocko.vme-project-item.v1\0{kind}\0{bounded_name}".encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()
    return f"vme-project-hmac:{digest}"


def _inventory_entry_semantics(row: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "item_id": row["item_id"],
        "project_kind": row["kind"],
        "state": row["state"],
        "revision": row["revision"],
        "size_bytes": row["size_bytes"],
        "modified_at_ns": row["modified_at_ns"],
        "recovered": row["recovered"],
        "change_token": row["change_token"],
    }


class AgentRockoVmeProjectStore:
    """Bounded, atomic project storage below AR's one public ingress."""

    def __init__(self, state_root: str | Path) -> None:
        self.state_root = Path(state_root).resolve(strict=False)
        self.root = self.state_root / "projects" / "vme"
        self.current_path = self.root / "current_project.json"
        self.named_root = self.root / "named"
        self.inventory_path = self.root / "project-inventory.json"
        self.inventory_namespace_path = self.root / ".project-inventory-namespace"
        self._lock = threading.RLock()

    @classmethod
    def from_environment(cls) -> "AgentRockoVmeProjectStore":
        default_root: str | Path
        if os.name == "posix":
            default_root = "/var/lib/agent-rocko"
        else:
            default_root = Path.cwd() / "state"
        return cls(os.environ.get("AR_STATE_ROOT", str(default_root)))

    def schema(self) -> dict[str, Any]:
        return {
            "schema": VME_PROJECT_SCHEMA,
            "version": VME_PROJECT_VERSION,
            "persistence_contract": "ar.vme-project-foundation/1",
            "render_contract": VME_RENDER_CONTRACT,
            "max_project_bytes": MAX_VME_PROJECT_BYTES,
            "artifact_identity_required": True,
            "filesystem_paths_allowed": False,
            "full_timeline_semantics_qualified": True,
            "advanced_effect_rendering_qualified": False,
            "json_schema": json.loads(json.dumps(VME_PROJECT_FOUNDATION_SCHEMA)),
            "example": empty_vme_project(),
        }

    def _atomic_write_private_file(self, path: Path, raw: bytes) -> None:
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        descriptor, temporary_name = tempfile.mkstemp(
            prefix=f".{path.name}.", suffix=".tmp", dir=path.parent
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
            _fsync_directory(path.parent)
        finally:
            try:
                temporary.unlink()
            except FileNotFoundError:
                pass

    def _inventory_namespace(self) -> bytes:
        self._ensure_roots()
        try:
            metadata = self.inventory_namespace_path.lstat()
        except FileNotFoundError:
            namespace = secrets.token_bytes(32)
            self._atomic_write_private_file(self.inventory_namespace_path, namespace)
            return namespace
        if stat.S_ISLNK(metadata.st_mode) or not stat.S_ISREG(metadata.st_mode):
            raise ValueError("VME inventory namespace must be a private regular file")
        namespace = read_bounded_bytes(self.inventory_namespace_path, max_bytes=32)
        if len(namespace) != 32:
            raise ValueError("VME inventory namespace is corrupt")
        return namespace

    @staticmethod
    def _path_fingerprint(path: Path) -> dict[str, Any]:
        try:
            metadata = path.lstat()
        except FileNotFoundError:
            return {"state": "missing"}
        if stat.S_ISLNK(metadata.st_mode):
            return {"state": "symlink"}
        if not stat.S_ISREG(metadata.st_mode):
            return {"state": "other"}
        return {
            "state": "file",
            "size": int(metadata.st_size),
            "modified_ns": int(metadata.st_mtime_ns),
            "changed_ns": int(metadata.st_ctime_ns),
            "device": int(metadata.st_dev),
            "inode": int(metadata.st_ino),
        }

    @classmethod
    def _source_fingerprints(cls, path: Path | None) -> list[dict[str, Any]]:
        sources = ("primary",) + tuple(
            f"backup_{index}" for index in range(1, VME_PROJECT_BACKUPS + 1)
        )
        if path is None:
            return [{"source": source, "state": "unsupported"} for source in sources]
        candidates = (path,) + tuple(
            _backup_path(path, index) for index in range(1, VME_PROJECT_BACKUPS + 1)
        )
        return [
            {"source": source, **cls._path_fingerprint(candidate)}
            for source, candidate in zip(sources, candidates, strict=True)
        ]

    @staticmethod
    def _validate_fingerprints(value: Any) -> list[dict[str, Any]]:
        if not isinstance(value, list) or len(value) != VME_PROJECT_BACKUPS + 1:
            raise ValueError("VME inventory source fingerprints are invalid")
        expected_sources = ("primary",) + tuple(
            f"backup_{index}" for index in range(1, VME_PROJECT_BACKUPS + 1)
        )
        normalized: list[dict[str, Any]] = []
        for raw, expected_source in zip(value, expected_sources, strict=True):
            if not isinstance(raw, Mapping) or raw.get("source") != expected_source:
                raise ValueError("VME inventory fingerprint source is invalid")
            state = raw.get("state")
            if state not in {"missing", "symlink", "other", "unsupported", "file"}:
                raise ValueError("VME inventory fingerprint state is invalid")
            fingerprint: dict[str, Any] = {
                "source": expected_source,
                "state": state,
            }
            if state == "file":
                for field in (
                    "size",
                    "device",
                    "inode",
                ):
                    item = raw.get(field)
                    if isinstance(item, bool) or not isinstance(item, int) or item < 0:
                        raise ValueError(
                            f"VME inventory fingerprint {field} is invalid"
                        )
                    fingerprint[field] = item
                for field in ("modified_ns", "changed_ns"):
                    item = raw.get(field)
                    if isinstance(item, bool) or not isinstance(item, int):
                        raise ValueError(
                            f"VME inventory fingerprint {field} is invalid"
                        )
                    fingerprint[field] = item
            normalized.append(fingerprint)
        return normalized

    @staticmethod
    def _selected_path(path: Path, source: str) -> Path:
        if source == "primary":
            return path
        if source.startswith("backup_"):
            try:
                index = int(source.removeprefix("backup_"))
            except ValueError as exc:
                raise ValueError("VME recovery source is invalid") from exc
            if not 1 <= index <= VME_PROJECT_BACKUPS:
                raise ValueError("VME recovery source is invalid")
            return _backup_path(path, index)
        raise ValueError("VME recovery source is invalid")

    @staticmethod
    def _inventory_row_token_payload(row: Mapping[str, Any]) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "item_id": row["item_id"],
            "project_kind": row["kind"],
            "state": row["state"],
            "revision": row["revision"],
            "size_bytes": row["size_bytes"],
            "modified_at_ns": row["modified_at_ns"],
            "recovered": row["recovered"],
        }
        if row["state"] == "available":
            selected_source = row["selected_source"]
            payload["selected_source"] = selected_source
            payload["source_fingerprint"] = next(
                item
                for item in row["fingerprints"]
                if item["source"] == selected_source
            )
        else:
            payload["source_fingerprints"] = row["fingerprints"]
        return payload

    @classmethod
    def _unavailable_inventory_row(
        cls,
        *,
        namespace: bytes,
        kind: str,
        name: str,
        fingerprints: list[dict[str, Any]],
    ) -> dict[str, Any]:
        row: dict[str, Any] = {
            "item_id": _inventory_item_id(namespace, kind, name),
            "name": name,
            "kind": kind,
            "state": "unavailable",
            "revision": 0,
            "size_bytes": None,
            "modified_at_ns": None,
            "recovered": False,
            "selected_source": "unavailable",
            "fingerprints": fingerprints,
        }
        row["change_token"] = _keyed_inventory_token(
            namespace,
            "vme-project-metadata",
            cls._inventory_row_token_payload(row),
        )
        return row

    def _read_inventory_row(
        self,
        *,
        namespace: bytes,
        kind: str,
        name: str,
        path: Path | None,
    ) -> dict[str, Any]:
        fingerprints = self._source_fingerprints(path)
        if path is None:
            return self._unavailable_inventory_row(
                namespace=namespace,
                kind=kind,
                name=name,
                fingerprints=fingerprints,
            )
        for attempt in range(2):
            before = self._source_fingerprints(path)
            try:
                project, raw, recovery = self._read_with_recovery(path)
                selected_source = str(recovery["source"])
                selected_path = self._selected_path(path, selected_source)
                metadata = selected_path.lstat()
                if metadata.st_mtime_ns < 1:
                    raise ValueError("project modification time is invalid")
                after = self._source_fingerprints(path)
                if before != after and attempt == 0:
                    continue
                if before != after:
                    raise OSError("project changed while inventorying")
                row = {
                    "item_id": _inventory_item_id(namespace, kind, name),
                    "name": name,
                    "kind": kind,
                    "state": "available",
                    "revision": int(project["revision"]),
                    "size_bytes": len(raw),
                    "modified_at_ns": int(metadata.st_mtime_ns),
                    "recovered": selected_source != "primary",
                    "selected_source": selected_source,
                    "fingerprints": after,
                }
                row["change_token"] = _keyed_inventory_token(
                    namespace,
                    "vme-project-metadata",
                    self._inventory_row_token_payload(row),
                )
                return row
            except (FileNotFoundError, OSError, ValueError) as error:
                after = self._source_fingerprints(path)
                if before != after and attempt == 0:
                    continue
                note_failure(
                    "vme.project_unreadable",
                    "A saved video project could not be read, so it is listed as unavailable.",
                    component="vme_project_store",
                    error=error,
                    code="vme.project_unreadable",
                    project_kind=kind,
                    attempts=attempt + 1,
                    correlation={"project": hashlib.sha256(name.encode("utf-8", "replace")).hexdigest()[:16]},
                )
                return self._unavailable_inventory_row(
                    namespace=namespace,
                    kind=kind,
                    name=name,
                    fingerprints=after,
                )
        raise AssertionError("bounded VME inventory retry exhausted")

    @classmethod
    def _validate_inventory_row(cls, value: Any, namespace: bytes) -> dict[str, Any]:
        if not isinstance(value, Mapping):
            raise ValueError("VME inventory row is invalid")
        kind = value.get("kind")
        if kind not in {"current", "named"}:
            raise ValueError("VME inventory row kind is invalid")
        name = _bounded_inventory_name(value.get("name"))
        if kind == "current" and name != "current":
            raise ValueError("VME current inventory identity is invalid")
        item_id = value.get("item_id")
        if item_id != _inventory_item_id(namespace, kind, name):
            raise ValueError("VME inventory row identity is invalid")
        state = value.get("state")
        if state not in {"available", "unavailable"}:
            raise ValueError("VME inventory row state is invalid")
        fingerprints = cls._validate_fingerprints(value.get("fingerprints"))
        selected_source = value.get("selected_source")
        row = {
            "item_id": item_id,
            "name": name,
            "kind": kind,
            "state": state,
            "revision": value.get("revision"),
            "size_bytes": value.get("size_bytes"),
            "modified_at_ns": value.get("modified_at_ns"),
            "recovered": value.get("recovered"),
            "selected_source": selected_source,
            "fingerprints": fingerprints,
            "change_token": value.get("change_token"),
        }
        entry = cls._inventory_entry(row)
        if state == "available":
            if selected_source not in {
                "primary",
                *(f"backup_{index}" for index in range(1, VME_PROJECT_BACKUPS + 1)),
            }:
                raise ValueError("VME inventory selected source is invalid")
            selected = next(
                item for item in fingerprints if item["source"] == selected_source
            )
            if (
                selected["state"] != "file"
                or selected["size"] != entry.size_bytes
                or selected["modified_ns"] != entry.modified_at_ns
                or entry.recovered != (selected_source != "primary")
            ):
                raise ValueError("VME inventory selected metadata is inconsistent")
        elif selected_source != "unavailable":
            raise ValueError("unavailable VME inventory source is invalid")
        expected_token = _keyed_inventory_token(
            namespace,
            "vme-project-metadata",
            cls._inventory_row_token_payload(row),
        )
        if row["change_token"] != expected_token:
            raise ValueError("VME inventory row token is invalid")
        return row

    @staticmethod
    def _inventory_entry(row: Mapping[str, Any]) -> VmeProjectInventoryEntry:
        return VmeProjectInventoryEntry(
            item_id=row["item_id"],
            project_kind=row["kind"],
            state=row["state"],
            revision=row["revision"],
            size_bytes=row["size_bytes"],
            modified_at_ns=row["modified_at_ns"],
            recovered=row["recovered"],
            change_token=row["change_token"],
        )

    @classmethod
    def _inventory_collection_token(
        cls,
        namespace: bytes,
        rows: list[dict[str, Any]],
        *,
        truncated: bool,
    ) -> str:
        return _keyed_inventory_token(
            namespace,
            "vme-inventory",
            {
                "schema": VME_PROJECT_INVENTORY_SCHEMA,
                "version": VME_PROJECT_INVENTORY_VERSION,
                "items": [_inventory_entry_semantics(row) for row in rows],
                "truncated": truncated,
            },
        )

    @classmethod
    def _validate_inventory_document(
        cls, value: Any, namespace: bytes
    ) -> dict[str, Any]:
        if not isinstance(value, Mapping):
            raise ValueError("VME inventory index is invalid")
        if (
            value.get("schema") != VME_PROJECT_INVENTORY_SCHEMA
            or value.get("version") != VME_PROJECT_INVENTORY_VERSION
        ):
            raise ValueError("VME inventory index version is unsupported")
        revision = value.get("revision")
        if isinstance(revision, bool) or not isinstance(revision, int) or revision < 1:
            raise ValueError("VME inventory index revision is invalid")
        truncated = value.get("truncated")
        if not isinstance(truncated, bool):
            raise TypeError("VME inventory truncation flag must be boolean")
        raw_rows = value.get("projects")
        if not isinstance(raw_rows, list) or len(raw_rows) > MAX_VME_PROJECTS + 1:
            raise ValueError("VME inventory project rows exceed their bound")
        rows = [cls._validate_inventory_row(row, namespace) for row in raw_rows]
        item_ids = tuple(row["item_id"] for row in rows)
        source_ids = tuple((row["kind"], row["name"]) for row in rows)
        if item_ids != tuple(sorted(set(item_ids))) or len(source_ids) != len(
            set(source_ids)
        ):
            raise ValueError("VME inventory rows are not unique and sorted")
        change_token = value.get("change_token")
        expected_token = cls._inventory_collection_token(
            namespace, rows, truncated=truncated
        )
        if change_token != expected_token:
            raise ValueError("VME inventory collection token is invalid")
        return {
            "schema": VME_PROJECT_INVENTORY_SCHEMA,
            "version": VME_PROJECT_INVENTORY_VERSION,
            "revision": revision,
            "change_token": expected_token,
            "truncated": truncated,
            "projects": rows,
        }

    def _load_inventory_document(self, namespace: bytes) -> dict[str, Any] | None:
        try:
            metadata = self.inventory_path.lstat()
            if stat.S_ISLNK(metadata.st_mode) or not stat.S_ISREG(metadata.st_mode):
                raise ValueError("VME inventory index must be a regular file")
            raw = read_bounded_bytes(
                self.inventory_path, max_bytes=MAX_VME_PROJECT_INVENTORY_BYTES
            )
            value = loads_bounded_json(raw, max_bytes=MAX_VME_PROJECT_INVENTORY_BYTES)
            return self._validate_inventory_document(value, namespace)
        except (
            BoundedJsonError,
            FileNotFoundError,
            OSError,
            TypeError,
            UnicodeError,
            ValueError,
            json.JSONDecodeError,
        ):
            return None

    def _write_inventory_document(self, document: Mapping[str, Any]) -> None:
        self._atomic_write_private_file(
            self.inventory_path, _inventory_json_bytes(document)
        )

    def _inventory_source_specs(
        self,
    ) -> tuple[list[tuple[str, str, Path | None]], bool]:
        self._ensure_current()
        entries = self._named_directory_names()
        truncated = len(entries) > MAX_VME_PROJECTS
        specs: list[tuple[str, str, Path | None]] = [
            ("current", "current", self.current_path)
        ]
        for name in entries[:MAX_VME_PROJECTS]:
            bounded_name = None
            try:
                bounded_name = _bounded_inventory_name(name)
                path: Path | None = self._named_path(name)
            except ValueError:
                path = None
                if bounded_name is None:
                    bounded_name = "invalid-" + hashlib.sha256(os.fsencode(name)).hexdigest()[:32]
            specs.append(("named", bounded_name, path))
        return specs, truncated

    def _reconcile_inventory(self, namespace: bytes) -> dict[str, Any]:
        previous = self._load_inventory_document(namespace)
        previous_rows = {
            (row["kind"], row["name"]): row
            for row in (() if previous is None else previous["projects"])
        }
        specs, truncated = self._inventory_source_specs()
        rows: list[dict[str, Any]] = []
        for kind, name, path in specs:
            fingerprints = self._source_fingerprints(path)
            prior = previous_rows.get((kind, name))
            if prior is not None and prior["fingerprints"] == fingerprints:
                rows.append(prior)
            else:
                rows.append(
                    self._read_inventory_row(
                        namespace=namespace,
                        kind=kind,
                        name=name,
                        path=path,
                    )
                )
        rows.sort(key=lambda row: row["item_id"])
        change_token = self._inventory_collection_token(
            namespace, rows, truncated=truncated
        )
        if previous is None:
            revision = 1
        elif previous["change_token"] == change_token:
            revision = previous["revision"]
        elif previous["revision"] >= 9_223_372_036_854_775_807:
            raise OverflowError("VME inventory revision is exhausted")
        else:
            revision = previous["revision"] + 1
        document = {
            "schema": VME_PROJECT_INVENTORY_SCHEMA,
            "version": VME_PROJECT_INVENTORY_VERSION,
            "revision": revision,
            "change_token": change_token,
            "truncated": truncated,
            "projects": rows,
        }
        document = self._validate_inventory_document(document, namespace)
        if previous != document:
            self._write_inventory_document(document)
        return document

    def inventory_page(
        self,
        *,
        after_item_id: str | None = None,
        limit: int = MAX_VME_PROJECT_INVENTORY_PAGE,
    ) -> VmeProjectInventoryPage:
        """Return a reconciled keyset page without rereading unchanged projects."""

        if after_item_id is not None and (
            not isinstance(after_item_id, str)
            or _INVENTORY_CURSOR.fullmatch(after_item_id) is None
        ):
            raise ValueError("VME inventory after_item_id is invalid")
        if (
            isinstance(limit, bool)
            or not isinstance(limit, int)
            or not 1 <= limit <= MAX_VME_PROJECT_INVENTORY_PAGE
        ):
            raise ValueError("VME inventory page limit is invalid")
        with self._lock:
            namespace = self._inventory_namespace()
            document = self._reconcile_inventory(namespace)
            rows = document["projects"]
            item_ids = tuple(row["item_id"] for row in rows)
            start = (
                0 if after_item_id is None else bisect_right(item_ids, after_item_id)
            )
            selected_rows = rows[start : start + limit]
            projects = tuple(self._inventory_entry(row) for row in selected_rows)
            next_item_id = projects[-1].item_id if projects else after_item_id
            return VmeProjectInventoryPage(
                revision=document["revision"],
                change_token=document["change_token"],
                after_item_id=after_item_id,
                next_item_id=next_item_id,
                requested_limit=limit,
                projects=projects,
                has_more=start + len(projects) < len(rows),
                truncated=document["truncated"],
                unavailable_count=sum(row["state"] == "unavailable" for row in rows),
            )

    def _ensure_roots(self) -> None:
        self.named_root.mkdir(parents=True, exist_ok=True, mode=0o700)

    def _named_dir(self, name: str) -> Path:
        candidate = self.named_root / _sanitize_name(name)
        if candidate.is_symlink():
            raise ValueError("project directory cannot be a symbolic link")
        if candidate.resolve(strict=False).parent != self.named_root.resolve(
            strict=False
        ):
            raise ValueError("project path escaped the managed root")
        return candidate

    def _named_path(self, name: str) -> Path:
        return self._named_dir(name) / "project.json"

    def _read_candidate(self, path: Path) -> tuple[dict[str, Any], bytes]:
        metadata = path.lstat()
        if stat.S_ISLNK(metadata.st_mode) or not stat.S_ISREG(metadata.st_mode):
            raise ValueError("project candidate must be a regular file")
        raw = read_bounded_bytes(path, max_bytes=MAX_VME_PROJECT_BYTES)
        try:
            value = loads_bounded_json(raw, max_bytes=MAX_VME_PROJECT_BYTES)
        except (BoundedJsonError, UnicodeError, json.JSONDecodeError) as exc:
            raise ValueError("project file is invalid") from exc
        return _validated_project(value), raw

    def _read_with_recovery(
        self, path: Path
    ) -> tuple[dict[str, Any], bytes, dict[str, Any]]:
        candidates = (("primary", path),) + tuple(
            (f"backup_{index}", _backup_path(path, index))
            for index in range(1, VME_PROJECT_BACKUPS + 1)
        )
        found = False
        for source, candidate in candidates:
            try:
                project, raw = self._read_candidate(candidate)
                return (
                    project,
                    raw,
                    {
                        "recovered": source != "primary",
                        "source": source,
                    },
                )
            except FileNotFoundError:
                continue
            except (OSError, TypeError, ValueError) as error:
                note_failure(
                    "vme.project_file_invalid",
                    "A saved video project file was unreadable or invalid, so an older backup copy is tried.",
                    component="vme_project_store",
                    error=error,
                    code="vme.project_file_invalid",
                    source=source,
                    correlation={"project": hashlib.sha256(str(path).encode("utf-8", "replace")).hexdigest()[:16],
                                 "source": source},
                )
                found = True
                continue
        if found:
            raise ValueError("project and all bounded backups are invalid")
        raise FileNotFoundError(path.name)

    @staticmethod
    def _change_token(kind: str, raw: bytes) -> str:
        digest = hashlib.sha256(raw).hexdigest()[:24]
        return f"{kind}:sha256:{digest}"

    def _atomic_write(self, path: Path, project: Mapping[str, Any]) -> bytes:
        raw = _json_bytes(project)
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        if path.exists() or path.is_symlink():
            for index in range(VME_PROJECT_BACKUPS, 1, -1):
                prior = _backup_path(path, index - 1)
                if prior.is_file() and not prior.is_symlink():
                    shutil.copy2(prior, _backup_path(path, index))
            if path.is_file() and not path.is_symlink():
                shutil.copy2(path, _backup_path(path, 1))
        descriptor, temporary_name = tempfile.mkstemp(
            prefix=f".{path.name}.", suffix=".tmp", dir=path.parent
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
            _fsync_directory(path.parent)
        finally:
            try:
                temporary.unlink()
            except FileNotFoundError:
                pass
        return raw

    def _ensure_current(self) -> None:
        self._ensure_roots()
        if not self.current_path.exists():
            try:
                self._read_with_recovery(self.current_path)
            except (FileNotFoundError, ValueError):
                self._atomic_write(self.current_path, empty_vme_project())

    def _named_directory_names(self) -> list[str]:
        self._ensure_roots()
        with os.scandir(self.named_root) as scanner:
            return sorted(
                (
                    entry.name
                    for entry in scanner
                    if entry.is_dir(follow_symlinks=False)
                ),
                key=str.casefold,
            )

    @staticmethod
    def _public_metadata(
        *,
        name: str,
        kind: str,
        path: Path,
        project: Mapping[str, Any],
        raw: bytes,
    ) -> dict[str, Any]:
        metadata = path.stat()
        return {
            "name": name,
            "kind": kind,
            "size": len(raw),
            "modified": datetime.fromtimestamp(
                metadata.st_mtime, timezone.utc
            ).isoformat(timespec="seconds"),
            "modified_ns": metadata.st_mtime_ns,
            "change_token": AgentRockoVmeProjectStore._change_token(kind, raw),
            "revision": int(project["revision"]),
        }

    def list_projects(self) -> dict[str, Any]:
        with self._lock:
            self._ensure_current()
            rows: list[dict[str, Any]] = []
            current, raw, recovery = self._read_with_recovery(self.current_path)
            row = self._public_metadata(
                name="current",
                kind="current",
                path=self._selected_path(self.current_path, recovery["source"]),
                project=current,
                raw=raw,
            )
            row["recovery"] = recovery
            rows.append(row)
            entries = self._named_directory_names()
            truncated = len(entries) > MAX_VME_PROJECTS
            for name in entries[:MAX_VME_PROJECTS]:
                try:
                    path = self._named_path(name)
                    project, raw, recovery = self._read_with_recovery(path)
                    row = self._public_metadata(
                        name=name,
                        kind="named",
                        path=self._selected_path(path, recovery["source"]),
                        project=project,
                        raw=raw,
                    )
                    row["recovery"] = recovery
                    rows.append(row)
                except (FileNotFoundError, OSError, ValueError) as error:
                    note_failure(
                        "vme.project_unreadable",
                        "A saved video project could not be read, so it is listed as unavailable.",
                        component="vme_project_store",
                        error=error,
                        code="vme.project_unreadable",
                        project_kind="named",
                        correlation={"project": hashlib.sha256(name.encode("utf-8", "replace")).hexdigest()[:16]},
                    )
                    unavailable = {"name": name, "kind": "named", "state": "unavailable"}
                    try:
                        observed = self._read_inventory_row(
                            namespace=self._inventory_namespace(), kind="named", name=name,
                            path=self._named_path(name),
                        )
                        if observed["state"] == "unavailable":
                            unavailable["change_token"] = observed["change_token"]
                    except (OSError, ValueError):
                        pass  # Unsafe names/paths stay visible, without a removal offer.
                    rows.append(unavailable)
            return {"projects": rows, "truncated": truncated}

    def load_current(self) -> dict[str, Any]:
        with self._lock:
            self._ensure_current()
            project, raw, recovery = self._read_with_recovery(self.current_path)
            return {
                "project": project,
                "change_token": self._change_token("current", raw),
                "recovery": recovery,
            }

    def save_current(
        self,
        project: Mapping[str, Any],
        *,
        expected_change_token: str | None,
    ) -> dict[str, Any]:
        with self._lock:
            current = self.load_current()
            token = str(current["change_token"])
            if expected_change_token is not None and expected_change_token != token:
                raise VmeProjectConflictError(
                    "current project changed; reload before saving",
                    current_revision=0,
                    current_change_token=token,
                )
            prepared = _prepare_project(project, revision=0)
            raw = self._atomic_write(self.current_path, prepared)
            return {
                "project": prepared,
                "change_token": self._change_token("current", raw),
            }

    def load_named(self, name: str) -> dict[str, Any]:
        safe_name = _sanitize_name(name)
        with self._lock:
            project, raw, recovery = self._read_with_recovery(
                self._named_path(safe_name)
            )
            return {
                "name": safe_name,
                "revision": int(project["revision"]),
                "change_token": self._change_token("named", raw),
                "project": project,
                "recovery": recovery,
            }

    def save_named(
        self,
        project: Mapping[str, Any],
        *,
        name: str,
        expected_revision: int | None,
    ) -> dict[str, Any]:
        safe_name = _sanitize_name(name)
        with self._lock:
            self._ensure_roots()
            path = self._named_path(safe_name)
            existing: dict[str, Any] | None = None
            try:
                existing, _raw, _recovery = self._read_with_recovery(path)
            except FileNotFoundError:
                if len(self._named_directory_names()) >= MAX_VME_PROJECTS:
                    raise ValueError("named project limit reached") from None
            disk_revision = int(existing["revision"]) if existing is not None else 0
            if expected_revision is not None and expected_revision != disk_revision:
                raise VmeProjectConflictError(
                    f"project {safe_name!r} changed; reload before saving",
                    current_revision=disk_revision,
                )
            prepared = _prepare_project(
                project,
                revision=disk_revision + 1,
                name=safe_name,
            )
            raw = self._atomic_write(path, prepared)
            return {
                "name": safe_name,
                "revision": int(prepared["revision"]),
                "change_token": self._change_token("named", raw),
                "project": prepared,
                "media_imported": False,
                "metadata_only": True,
            }

    def quarantine_unreadable(
        self, *, name: str, expected_change_token: str, quarantine_id: str, confirmed: bool,
    ) -> dict[str, Any]:
        """Atomically set aside unreadable documents without deleting any bytes."""
        if confirmed is not True:
            raise ValueError("project quarantine requires confirm=true")
        if not re.fullmatch(r"[a-f0-9]{64}", quarantine_id):
            raise ValueError("invalid project quarantine identity")
        safe_name = _sanitize_name(name)
        with self._lock:
            project_dir = self._named_dir(safe_name)
            quarantine = self.root / "quarantined-projects"
            target = quarantine / quarantine_id
            for path in (self.root, self.named_root, quarantine, target):
                try:
                    info = path.lstat()
                except FileNotFoundError:
                    continue
                if (not stat.S_ISDIR(info.st_mode) or stat.S_ISLNK(info.st_mode)
                        or getattr(info, "st_file_attributes", 0)
                        & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)):
                    raise ValueError("project quarantine path must be a real managed directory")
            if target.exists():
                # A durably reserved command may have moved the folder before
                # its completion receipt was saved. Never touch a new namesake.
                return {"quarantined": True, "quarantine_id": quarantine_id}
            if not project_dir.exists():
                raise FileNotFoundError(safe_name)
            observed = self._read_inventory_row(
                namespace=self._inventory_namespace(), kind="named", name=safe_name,
                path=self._named_path(safe_name),
            )
            if (observed["state"] != "unavailable"
                    or observed["change_token"] != expected_change_token):
                raise VmeProjectConflictError(
                    "project changed or became readable; reload before removing",
                    current_revision=observed["revision"],
                    current_change_token=observed["change_token"],
                )
            info = project_dir.lstat()
            if (not stat.S_ISDIR(info.st_mode)
                    or getattr(info, "st_file_attributes", 0)
                    & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)):
                raise ValueError("project quarantine source must be a real directory")
            quarantine.mkdir(mode=0o700, exist_ok=True)
            if sum(1 for _ in quarantine.iterdir()) >= MAX_VME_PROJECTS:
                raise ValueError("project quarantine limit reached; preserve or remove archived folders first")
            # Both resolved paths are inside this store; rename is on one volume.
            if (project_dir.resolve(strict=True).parent != self.named_root.resolve(strict=True)
                    or target.resolve(strict=False).parent != quarantine.resolve(strict=True)
                    or quarantine.resolve(strict=True).parent != self.root.resolve(strict=True)):
                raise ValueError("project quarantine escaped the managed root")
            project_dir.rename(target)
            _fsync_directory(self.named_root)
            _fsync_directory(quarantine)
            return {"quarantined": True, "quarantine_id": quarantine_id}

    def delete_named(
        self,
        *,
        name: str,
        expected_revision: int,
        confirmed: bool,
    ) -> dict[str, Any]:
        if not confirmed:
            raise ValueError("project deletion requires confirm=true")
        safe_name = _sanitize_name(name)
        with self._lock:
            current = self.load_named(safe_name)
            disk_revision = int(current["revision"])
            if expected_revision != disk_revision:
                raise VmeProjectConflictError(
                    f"project {safe_name!r} changed; reload before deleting",
                    current_revision=disk_revision,
                )
            project_dir = self._named_dir(safe_name)
            resolved_root = self.named_root.resolve(strict=True)
            resolved_project = project_dir.resolve(strict=True)
            if resolved_project.parent != resolved_root or project_dir.is_symlink():
                raise ValueError("project deletion target is outside the managed root")
            shutil.rmtree(resolved_project)
            _fsync_directory(resolved_root)
            return {"name": safe_name, "deleted": True, "revision": disk_revision}


__all__ = [
    "AgentRockoVmeProjectStore",
    "MAX_VME_ANALYZED_BEAT_ATTACHMENTS",
    "MAX_VME_PROJECT_BYTES",
    "MAX_VME_PROJECT_INVENTORY_BYTES",
    "MAX_VME_PROJECT_INVENTORY_PAGE",
    "MAX_VME_PROJECTS",
    "MAX_VME_MEDIA_ITEMS",
    "MAX_VME_CLIPS",
    "MAX_VME_TRACKS",
    "MAX_VME_TRANSITIONS",
    "VME_PROJECT_FOUNDATION_SCHEMA",
    "VME_PROJECT_INVENTORY_SCHEMA",
    "VME_PROJECT_INVENTORY_VERSION",
    "VME_PROJECT_SCHEMA",
    "VME_PROJECT_VERSION",
    "VME_RENDER_CONTRACT",
    "VmeProjectConflictError",
    "VmeProjectInventoryEntry",
    "VmeProjectInventoryPage",
    "empty_vme_project",
]
