"""Pure qualification for artifact-backed VME analyzed-beat sources.

This module deliberately owns no artifact store, project persistence, process,
or FFmpeg behavior.  Product code collects exact immutable CAS facts and hands
them to this core; the core returns only a frozen, path-free semantic result.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from .audio_beat_analysis import (
    BEAT_ANALYSIS_BACKEND,
    BEAT_ANALYSIS_ENGINE_VERSION,
    BEAT_ANALYSIS_MAX_BEATS,
    BEAT_ANALYSIS_MAX_SECONDS,
    BEAT_ANALYSIS_SAMPLE_RATE,
    BEAT_MAP_SCHEMA,
    normalize_audio_beat_settings,
)


MAX_AUDIO_BEAT_ATTACHMENT_SOURCES = 16
MAX_AUDIO_BEAT_DOCUMENT_BYTES = 6 * 1024 * 1024
MAX_AUDIO_BEAT_DOCUMENT_EVENTS = BEAT_ANALYSIS_MAX_BEATS
AUDIO_BEAT_MAP_MEDIA_TYPE = "application/vnd.agent-rocko.vme-beat-map+json"
AUDIO_BEAT_RECEIPT_MEDIA_TYPE = (
    "application/vnd.agent-rocko.vme-beat-analysis-receipt+json"
)
AUDIO_BEAT_ARTIFACT_PRODUCER = "agent-rocko.vme.beat-analysis"

_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,95}$")
_OPAQUE_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/-]{0,159}$")
_ARTIFACT_ID = re.compile(r"^sha256:[0-9a-f]{64}$")
_SHA256 = re.compile(r"^[0-9a-f]{64}$")
_ANALYZED_MODES = frozenset({"audio_clip", "audio_track"})
_UNAVAILABLE_MODES = frozenset({"generated", "mix"})
_ATTACHMENT_COMMON_FIELDS = frozenset(
    {
        "id",
        "mode",
        "beat_map_artifact_id",
        "processing_receipt_artifact_id",
        "offset",
    }
)
_AUDIO_CLIP_ATTACHMENT_FIELDS = _ATTACHMENT_COMMON_FIELDS | {"audio_clip_id"}
_AUDIO_TRACK_ATTACHMENT_FIELDS = _ATTACHMENT_COMMON_FIELDS | {"audio_track"}
_AUDIO_TRACK_MEMBERS_FIELDS = frozenset({"id", "mode", "audio_track", "offset", "attachments"})
_AUDIO_TRACK_MEMBER_FIELDS = frozenset({"audio_clip_id", "beat_map_artifact_id", "processing_receipt_artifact_id"})
_BEAT_MAP_FIELDS = frozenset(
    {
        "schema",
        "engine_version",
        "analysis_backend",
        "source",
        "algorithm",
        "sample_rate",
        "channels",
        "sample_format",
        "duration",
        "estimated_bpm",
        "beat_count",
        "truncated",
        "streaming",
        "beats",
        "truncation",
    }
)
_BEAT_SOURCE_FIELDS = frozenset(
    {"mode", "analysis", "artifact_id", "input_bytes", "analysis_window_seconds"}
)
_SETTINGS_FIELDS = frozenset(
    {"algorithm", "frequency_focus", "sensitivity", "min_interval", "max_beats"}
)
_STREAMING_FIELDS = frozenset({"energy_frames", "peak_pcm_buffer_samples"})
_TRUNCATION_FIELDS = frozenset(
    {"beat_limit_reached", "analysis_window_reached"}
)
_EVENT_FIELDS = frozenset({"time", "strength", "bar", "beat", "kind"})
_RECEIPT_FIELDS = frozenset(
    {
        "schema_version",
        "service",
        "operation_id",
        "request_sha256",
        "source_artifact_id",
        "beat_map_artifact_id",
        "settings",
        "analysis",
        "outer_resource_activity",
        "decode_process",
        "h2_governed",
        "contained",
        "cas_persisted",
        "gpu_used",
        "paths_exposed",
    }
)
_RECEIPT_ANALYSIS_FIELDS = frozenset(
    {
        "engine_version",
        "analysis_backend",
        "frequency_focus",
        "sample_rate",
        "duration",
        "beat_count",
        "estimated_bpm",
        "truncated",
    }
)
_RESOURCE_FIELDS = frozenset(
    {
        "authority",
        "resource_operation_id",
        "capability_id",
        "activity_kind",
        "status",
        "lease_id",
        "request_sha256",
        "scope",
        "external_job_attached",
    }
)
_PROCESS_FIELDS = frozenset(
    {
        "status",
        "command_sha256",
        "returncode",
        "started_at_ns",
        "completed_at_ns",
        "log_sha256",
        "log_bytes",
        "log_truncated",
        "lease_id",
        "request_sha256",
    }
)


class AudioBeatAttachmentError(ValueError):
    """An analyzed-beat descriptor or immutable artifact pair is invalid."""


def _exact_fields(value: Mapping[str, Any], expected: frozenset[str], field: str) -> None:
    observed = set(value)
    if observed != expected:
        missing = sorted(expected - observed)
        extra = sorted(observed - expected)
        details: list[str] = []
        if missing:
            details.append("missing " + ", ".join(missing))
        if extra:
            details.append("unsupported " + ", ".join(extra))
        raise AudioBeatAttachmentError(f"{field} fields differ: {'; '.join(details)}")


def _descriptor_fields(
    value: Mapping[str, Any], expected: frozenset[str], field: str
) -> None:
    required = expected - {"offset"}
    observed = set(value)
    missing = sorted(required - observed)
    extra = sorted(observed - expected)
    if missing or extra:
        details: list[str] = []
        if missing:
            details.append("missing " + ", ".join(missing))
        if extra:
            details.append("unsupported " + ", ".join(extra))
        raise AudioBeatAttachmentError(f"{field} fields differ: {'; '.join(details)}")


def _object(value: Any, field: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping) or any(
        not isinstance(key, str) for key in value
    ):
        raise AudioBeatAttachmentError(f"{field} must be an object")
    return value


def _array(value: Any, field: str) -> Sequence[Any]:
    if not isinstance(value, (list, tuple)):
        raise AudioBeatAttachmentError(f"{field} must be an array")
    return value


def _identifier(value: Any, field: str, *, opaque: bool = False) -> str:
    pattern = _OPAQUE_ID if opaque else _ID
    if not isinstance(value, str) or pattern.fullmatch(value) is None:
        raise AudioBeatAttachmentError(f"{field} must be a bounded opaque identifier")
    return value


def _artifact_id(value: Any, field: str) -> str:
    if not isinstance(value, str) or _ARTIFACT_ID.fullmatch(value) is None:
        raise AudioBeatAttachmentError(f"{field} must be a SHA-256 artifact identity")
    return value


def _sha256(value: Any, field: str) -> str:
    if not isinstance(value, str) or _SHA256.fullmatch(value) is None:
        raise AudioBeatAttachmentError(f"{field} must be lowercase SHA-256")
    return value


def _integer(value: Any, field: str, minimum: int, maximum: int) -> int:
    if (
        isinstance(value, bool)
        or not isinstance(value, int)
        or not minimum <= value <= maximum
    ):
        raise AudioBeatAttachmentError(f"{field} is outside its supported range")
    return value


def _number(value: Any, field: str, minimum: float, maximum: float) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise AudioBeatAttachmentError(f"{field} must be numeric")
    result = float(value)
    if not math.isfinite(result) or not minimum <= result <= maximum:
        raise AudioBeatAttachmentError(f"{field} is outside its supported range")
    return result


def _boolean(value: Any, field: str) -> bool:
    if not isinstance(value, bool):
        raise AudioBeatAttachmentError(f"{field} must be boolean")
    return value


def _canonical_bytes(value: Any, field: str) -> bytes:
    try:
        encoded = json.dumps(
            value,
            ensure_ascii=False,
            allow_nan=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
    except (RecursionError, TypeError, ValueError) as exc:
        raise AudioBeatAttachmentError(f"{field} must contain finite JSON") from exc
    if not encoded or len(encoded) > MAX_AUDIO_BEAT_DOCUMENT_BYTES:
        raise AudioBeatAttachmentError(f"{field} exceeds its JSON byte bound")
    return encoded


def _json_clone(value: Any, field: str) -> Any:
    return json.loads(_canonical_bytes(value, field).decode("utf-8"))


@dataclass(frozen=True, slots=True)
class AudioBeatAttachmentRequest:
    """One exact project source plus its immutable artifact identities."""

    source_id: str
    mode: str
    source_clip_id: str
    source_track: int
    source_media_id: str
    source_artifact_id: str
    source_size_bytes: int
    source_timeline_start: float
    source_in_time: float
    source_out_time: float
    beat_map_artifact_id: str
    processing_receipt_artifact_id: str
    offset: float
    combined_events: bool = False

    def __post_init__(self) -> None:
        if not isinstance(self.combined_events, bool):
            raise AudioBeatAttachmentError("combined_events must be boolean")
        _identifier(self.source_id, "source_id")
        if self.mode not in _ANALYZED_MODES:
            raise AudioBeatAttachmentError("mode must be audio_clip or audio_track")
        _identifier(self.source_clip_id, "source_clip_id")
        _integer(self.source_track, "source_track", 0, 200)
        _identifier(self.source_media_id, "source_media_id")
        _artifact_id(self.source_artifact_id, "source_artifact_id")
        _integer(self.source_size_bytes, "source_size_bytes", 1, (1 << 63) - 1)
        timeline_start = _number(
            self.source_timeline_start,
            "source_timeline_start",
            0.0,
            86_400.0,
        )
        source_in = _number(self.source_in_time, "source_in_time", 0.0, 86_400.0)
        source_out = _number(
            self.source_out_time, "source_out_time", 0.001, 86_400.0
        )
        if source_out <= source_in:
            raise AudioBeatAttachmentError("source_out_time must exceed source_in_time")
        _artifact_id(self.beat_map_artifact_id, "beat_map_artifact_id")
        _artifact_id(
            self.processing_receipt_artifact_id,
            "processing_receipt_artifact_id",
        )
        if self.beat_map_artifact_id == self.processing_receipt_artifact_id:
            raise AudioBeatAttachmentError("beat map and receipt identities must differ")
        offset = _number(self.offset, "offset", -3_600.0, 86_400.0)
        object.__setattr__(self, "source_timeline_start", timeline_start)
        object.__setattr__(self, "source_in_time", source_in)
        object.__setattr__(self, "source_out_time", source_out)
        object.__setattr__(self, "offset", offset)


@dataclass(frozen=True, slots=True)
class AudioBeatArtifactFacts:
    """Manifest facts plus one already bounded, parsed immutable document."""

    artifact_id: str
    media_type: str
    size_bytes: int
    producer: str
    operation_id: str
    parent_artifact_ids: tuple[str, ...]
    document: Mapping[str, Any]

    def __post_init__(self) -> None:
        _artifact_id(self.artifact_id, "artifact artifact_id")
        if (
            not isinstance(self.media_type, str)
            or not self.media_type
            or len(self.media_type) > 255
        ):
            raise AudioBeatAttachmentError("artifact media_type is invalid")
        _integer(self.size_bytes, "artifact size_bytes", 1, MAX_AUDIO_BEAT_DOCUMENT_BYTES)
        _identifier(self.producer, "artifact producer", opaque=True)
        _identifier(self.operation_id, "artifact operation_id", opaque=True)
        parents = tuple(self.parent_artifact_ids)
        if len(parents) > 256 or len(set(parents)) != len(parents):
            raise AudioBeatAttachmentError("artifact parent identities are invalid")
        for parent in parents:
            _artifact_id(parent, "artifact parent_artifact_id")
        _object(self.document, "artifact document")
        object.__setattr__(self, "parent_artifact_ids", parents)


@dataclass(frozen=True, slots=True)
class AudioBeatArtifactPairFacts:
    """Exact beat-map and processing-receipt facts loaded by product CAS."""

    beat_map: AudioBeatArtifactFacts
    processing_receipt: AudioBeatArtifactFacts

    def __post_init__(self) -> None:
        if not isinstance(self.beat_map, AudioBeatArtifactFacts) or not isinstance(
            self.processing_receipt, AudioBeatArtifactFacts
        ):
            raise TypeError("artifact pair facts have the wrong type")


@dataclass(frozen=True, slots=True)
class AudioBeatEvent:
    """One immutable source-time analyzed beat event."""

    time: float
    strength: float
    bar: int
    beat: int
    kind: str


@dataclass(frozen=True, slots=True)
class QualifiedAudioBeatAttachment:
    """Path-free analyzed beat source ready for deterministic compilation."""

    source_id: str
    mode: str
    source_clip_id: str
    source_track: int
    source_media_id: str
    source_artifact_id: str
    source_size_bytes: int
    source_timeline_start: float
    source_in_time: float
    source_out_time: float
    beat_map_artifact_id: str
    processing_receipt_artifact_id: str
    analysis_operation_id: str
    analysis_request_sha256: str
    map_duration: float
    offset: float
    events: tuple[AudioBeatEvent, ...]


def _timeline_lists(project: Mapping[str, Any]) -> tuple[Mapping[str, Any], list[Any]]:
    timeline = _object(project.get("timeline"), "project.timeline")
    clips = timeline.get("clips")
    if not isinstance(clips, list) or len(clips) > 10_000:
        raise AudioBeatAttachmentError("project.timeline.clips must be bounded")
    return timeline, clips


def _reject_nested_analyzed_sources(timeline: Mapping[str, Any], clips: list[Any]) -> None:
    containers: list[tuple[str, Mapping[str, Any]]] = []
    raw_tracks = timeline.get("tracks", [])
    if not isinstance(raw_tracks, list) or len(raw_tracks) > 201:
        raise AudioBeatAttachmentError("project.timeline.tracks must be bounded")
    for index, raw in enumerate(raw_tracks):
        containers.append((f"project.timeline.tracks[{index}]", _object(raw, "track")))
    for index, raw in enumerate(clips):
        containers.append((f"project.timeline.clips[{index}]", _object(raw, "clip")))
    background = timeline.get("background")
    if background is not None:
        containers.append(
            ("project.timeline.background", _object(background, "timeline.background"))
        )
    for field, container in containers:
        if "beat_sources" not in container:
            continue
        raw_sources = container["beat_sources"]
        if not isinstance(raw_sources, list):
            raise AudioBeatAttachmentError(f"{field}.beat_sources must be an array")
        for index, raw in enumerate(raw_sources):
            source = _object(raw, f"{field}.beat_sources[{index}]")
            mode = str(source.get("mode", "") or "").lower()
            if mode != "manual_bpm":
                raise AudioBeatAttachmentError(
                    "analyzed beat sources are supported only at timeline level"
                )


def _media_index(project: Mapping[str, Any]) -> dict[str, Mapping[str, Any]]:
    raw_media = project.get("media_bin")
    if not isinstance(raw_media, list) or len(raw_media) > 10_000:
        raise AudioBeatAttachmentError("project.media_bin must be bounded")
    result: dict[str, Mapping[str, Any]] = {}
    for index, raw in enumerate(raw_media):
        media = _object(raw, f"project.media_bin[{index}]")
        media_id = _identifier(media.get("media_id"), f"media_bin[{index}].media_id")
        if media_id in result:
            raise AudioBeatAttachmentError("project media identities must be unique")
        result[media_id] = media
    return result


def _track_types(timeline: Mapping[str, Any]) -> dict[int, str]:
    raw_tracks = timeline.get("tracks")
    if not isinstance(raw_tracks, list) or len(raw_tracks) > 201:
        raise AudioBeatAttachmentError("project.timeline.tracks must be bounded")
    result: dict[int, str] = {}
    for index, raw in enumerate(raw_tracks):
        track = _object(raw, f"timeline.tracks[{index}]")
        track_id = _integer(track.get("track"), f"timeline.tracks[{index}].track", 0, 200)
        track_type = track.get("type")
        if track_type not in {"video", "audio", "text"}:
            raise AudioBeatAttachmentError(f"timeline.tracks[{index}].type is invalid")
        if track_id in result:
            raise AudioBeatAttachmentError("project track identities must be unique")
        result[track_id] = str(track_type)
    return result


def _clip_identity(raw: Mapping[str, Any], index: int) -> str:
    return _identifier(raw.get("id"), f"timeline.clips[{index}].id")


def _concrete_audio_clip(
    clip: Mapping[str, Any],
    *,
    index: int,
    media: Mapping[str, Mapping[str, Any]],
    track_types: Mapping[int, str],
) -> bool:
    if clip.get("type") != "audio" or clip.get("placeholder") is not None:
        return False
    track = clip.get("track")
    if (
        isinstance(track, bool)
        or not isinstance(track, int)
        or track_types.get(track) != "audio"
    ):
        return False
    media_id = clip.get("media_id")
    return isinstance(media_id, str) and media_id in media


def _resolved_request(
    descriptor: Mapping[str, Any],
    *,
    clip: Mapping[str, Any],
    clip_index: int,
    media: Mapping[str, Mapping[str, Any]],
    track_types: Mapping[int, str],
) -> AudioBeatAttachmentRequest:
    if not _concrete_audio_clip(
        clip, index=clip_index, media=media, track_types=track_types
    ):
        raise AudioBeatAttachmentError("analyzed source must resolve a concrete audio clip")
    clip_id = _clip_identity(clip, clip_index)
    track = _integer(clip.get("track"), "source clip track", 0, 200)
    media_id = _identifier(clip.get("media_id"), "source clip media_id")
    source_media = media[media_id]
    artifact_id = _artifact_id(
        source_media.get("artifact_id"), "source media artifact_id"
    )
    sha256 = source_media.get("sha256")
    if sha256 != artifact_id.removeprefix("sha256:"):
        raise AudioBeatAttachmentError("source media artifact_id and sha256 disagree")
    media_type = source_media.get("media_type")
    if not isinstance(media_type, str) or not media_type.startswith("audio/"):
        raise AudioBeatAttachmentError("source media must have an audio media type")
    size_bytes = _integer(
        source_media.get("size_bytes"),
        "source media size_bytes",
        1,
        (1 << 63) - 1,
    )
    timeline_start = _number(
        clip.get("timeline_start", clip.get("start_at", 0.0)),
        "source clip timeline_start",
        0.0,
        86_400.0,
    )
    source_in = _number(
        clip.get("in_time", clip.get("start", 0.0)),
        "source clip in_time",
        0.0,
        86_400.0,
    )
    raw_out = clip.get("out_time", clip.get("end"))
    if raw_out is None:
        duration = _number(
            clip.get("duration"), "source clip duration", 0.001, 86_400.0
        )
        source_out = source_in + duration
        if source_out > 86_400.0:
            raise AudioBeatAttachmentError("source clip out_time exceeds its bound")
    else:
        source_out = _number(raw_out, "source clip out_time", 0.001, 86_400.0)
    return AudioBeatAttachmentRequest(
        source_id=_identifier(descriptor.get("id"), "beat source id"),
        mode=str(descriptor["mode"]),
        source_clip_id=clip_id,
        source_track=track,
        source_media_id=media_id,
        source_artifact_id=artifact_id,
        source_size_bytes=size_bytes,
        source_timeline_start=timeline_start,
        source_in_time=source_in,
        source_out_time=source_out,
        beat_map_artifact_id=_artifact_id(
            descriptor.get("beat_map_artifact_id"), "beat_map_artifact_id"
        ),
        processing_receipt_artifact_id=_artifact_id(
            descriptor.get("processing_receipt_artifact_id"),
            "processing_receipt_artifact_id",
        ),
        offset=_number(descriptor.get("offset", 0.0), "beat source offset", -3_600.0, 86_400.0),
        combined_events=descriptor.get("mode") == "audio_track" and "attachments" in descriptor,
    )


def validate_audio_track_beat_members(
    descriptor: Mapping[str, Any], timeline: Mapping[str, Any]
) -> tuple[Mapping[str, Any], ...]:
    """Validate an exact, bounded combination of one track's clip events.

    This combines analyzed events, never waveforms. Empty membership is only
    valid for an existing empty audio track; unresolved clips are not silence.
    """
    _descriptor_fields(descriptor, _AUDIO_TRACK_MEMBERS_FIELDS, "audio track beat source")
    _identifier(descriptor.get("id"), "audio track beat source id")
    if descriptor.get("mode") != "audio_track":
        raise AudioBeatAttachmentError("combined beat events require audio_track mode")
    track = _integer(descriptor.get("audio_track"), "audio_track", 0, 200)
    if _track_types(timeline).get(track) != "audio":
        raise AudioBeatAttachmentError("audio_track source must select an audio track")
    _number(descriptor.get("offset", 0.0), "beat source offset", -3_600.0, 86_400.0)
    members = descriptor.get("attachments")
    if not isinstance(members, list) or len(members) > MAX_AUDIO_BEAT_ATTACHMENT_SOURCES:
        raise AudioBeatAttachmentError("audio_track attachments must be a bounded array")
    member_ids: set[str] = set()
    for raw in members:
        member = _object(raw, "audio_track attachment")
        _exact_fields(member, _AUDIO_TRACK_MEMBER_FIELDS, "audio_track attachment")
        clip_id = _identifier(member.get("audio_clip_id"), "attachment audio_clip_id")
        if clip_id in member_ids:
            raise AudioBeatAttachmentError("audio_track attachment clip identities must be unique")
        member_ids.add(clip_id)
        beat_map = _artifact_id(member.get("beat_map_artifact_id"), "beat_map_artifact_id")
        receipt = _artifact_id(member.get("processing_receipt_artifact_id"), "processing_receipt_artifact_id")
        if beat_map == receipt:
            raise AudioBeatAttachmentError("beat map and receipt identities must differ")
    clips = timeline.get("clips")
    if not isinstance(clips, list) or len(clips) > 10_000:
        raise AudioBeatAttachmentError("project.timeline.clips must be bounded")
    selected_ids: set[str] = set()
    for index, raw in enumerate(clips):
        clip = _object(raw, f"timeline.clips[{index}]")
        if clip.get("track") != track:
            continue
        if clip.get("type") != "audio" or clip.get("placeholder") is not None:
            raise AudioBeatAttachmentError("audio_track attachments require concrete audio clips")
        clip_id = _clip_identity(clip, index)
        if clip_id in selected_ids:
            raise AudioBeatAttachmentError("project clip identities must be unique")
        selected_ids.add(clip_id)
    if member_ids != selected_ids:
        raise AudioBeatAttachmentError("audio_track attachments must cover exactly every clip on the selected track")
    return tuple(members)


def collect_audio_beat_attachment_requests(
    project: Mapping[str, Any],
) -> tuple[AudioBeatAttachmentRequest, ...]:
    """Collect and resolve strict timeline-level analyzed source descriptors."""

    project = _object(project, "project")
    timeline, clips = _timeline_lists(project)
    _reject_nested_analyzed_sources(timeline, clips)
    raw_sources = timeline.get("beat_sources", [])
    if not isinstance(raw_sources, list):
        raise AudioBeatAttachmentError("project.timeline.beat_sources must be an array")
    analyzed: list[Mapping[str, Any]] = []
    seen_ids: set[str] = set()
    for index, raw in enumerate(raw_sources):
        source = _object(raw, f"timeline.beat_sources[{index}]")
        mode = str(source.get("mode", "") or "").lower()
        if mode == "manual_bpm":
            continue
        if mode in _UNAVAILABLE_MODES:
            raise AudioBeatAttachmentError(
                f"timeline.beat_sources[{index}].mode {mode} is not qualified"
            )
        if mode not in _ANALYZED_MODES:
            raise AudioBeatAttachmentError(
                f"timeline.beat_sources[{index}].mode is unsupported"
            )
        expected_fields = (
            _AUDIO_TRACK_MEMBERS_FIELDS
            if mode == "audio_track" and "attachments" in source else
            _AUDIO_CLIP_ATTACHMENT_FIELDS
            if mode == "audio_clip"
            else _AUDIO_TRACK_ATTACHMENT_FIELDS
        )
        _descriptor_fields(source, expected_fields, f"timeline.beat_sources[{index}]")
        source_id = _identifier(source.get("id"), f"timeline.beat_sources[{index}].id")
        if source_id in seen_ids:
            raise AudioBeatAttachmentError("analyzed beat source ids must be unique")
        seen_ids.add(source_id)
        if mode == "audio_clip":
            _identifier(source.get("audio_clip_id"), "audio_clip_id")
        else:
            _integer(source.get("audio_track"), "audio_track", 0, 200)
        analyzed.append(source)
    if len(analyzed) > MAX_AUDIO_BEAT_ATTACHMENT_SOURCES:
        raise AudioBeatAttachmentError("analyzed beat source count exceeds its bound")
    if not analyzed:
        return ()

    media = _media_index(project)
    track_types = _track_types(timeline)
    clip_rows = [_object(raw, f"timeline.clips[{index}]") for index, raw in enumerate(clips)]
    clip_ids: dict[str, tuple[int, Mapping[str, Any]]] = {}
    for index, clip in enumerate(clip_rows):
        clip_id = _clip_identity(clip, index)
        if clip_id in clip_ids:
            raise AudioBeatAttachmentError("project clip identities must be unique")
        clip_ids[clip_id] = (index, clip)

    result: list[AudioBeatAttachmentRequest] = []
    for descriptor in analyzed:
        mode = str(descriptor["mode"])
        if mode == "audio_track" and "attachments" in descriptor:
            members = validate_audio_track_beat_members(descriptor, timeline)
            for member in members:
                clip_index, clip = clip_ids[str(member["audio_clip_id"])]
                result.append(_resolved_request(
                    {**descriptor, **member}, clip=clip, clip_index=clip_index,
                    media=media, track_types=track_types,
                ))
                if len(result) > MAX_AUDIO_BEAT_ATTACHMENT_SOURCES:
                    raise AudioBeatAttachmentError("analyzed beat attachment count exceeds its bound")
            continue
        if mode == "audio_clip":
            target = clip_ids.get(str(descriptor["audio_clip_id"]))
            if target is None:
                raise AudioBeatAttachmentError("audio_clip source references an unknown clip")
            clip_index, clip = target
        else:
            requested_track = int(descriptor["audio_track"])
            if track_types.get(requested_track) != "audio":
                raise AudioBeatAttachmentError("audio_track source must select an audio track")
            candidates = [
                (index, clip)
                for index, clip in enumerate(clip_rows)
                if clip.get("track") == requested_track
                and _concrete_audio_clip(
                    clip,
                    index=index,
                    media=media,
                    track_types=track_types,
                )
            ]
            if len(candidates) != 1:
                raise AudioBeatAttachmentError(
                    "audio_track source must resolve exactly one concrete audio clip"
                )
            clip_index, clip = candidates[0]
        result.append(
            _resolved_request(
                descriptor,
                clip=clip,
                clip_index=clip_index,
                media=media,
                track_types=track_types,
            )
        )
        if len(result) > MAX_AUDIO_BEAT_ATTACHMENT_SOURCES:
            raise AudioBeatAttachmentError("analyzed beat attachment count exceeds its bound")
    return tuple(result)


def _settings(value: Any, field: str) -> dict[str, Any]:
    settings = _object(value, field)
    _exact_fields(settings, _SETTINGS_FIELDS, field)
    try:
        return normalize_audio_beat_settings(settings)
    except ValueError as exc:
        raise AudioBeatAttachmentError(str(exc)) from exc


def _estimated_bpm(value: Any, field: str) -> float | None:
    if value is None:
        return None
    return _number(value, field, 20.0, 320.0)


def _validate_resource_evidence(value: Any) -> tuple[str, str]:
    evidence = _object(value, "receipt.outer_resource_activity")
    _exact_fields(evidence, _RESOURCE_FIELDS, "receipt.outer_resource_activity")
    expected = {
        "authority": "agent-rocko.global-resource-broker/creative-activity-v1",
        "capability_id": "vme.beats",
        "activity_kind": "media_job",
        "status": "active",
        "scope": "source_verify_decode_analyze_persist_cleanup",
        "external_job_attached": True,
    }
    if any(evidence.get(key) != expected_value for key, expected_value in expected.items()):
        raise AudioBeatAttachmentError("receipt resource evidence is inconsistent")
    _identifier(
        evidence.get("resource_operation_id"),
        "receipt resource operation_id",
        opaque=True,
    )
    lease_id = _identifier(evidence.get("lease_id"), "receipt lease_id", opaque=True)
    resource_request_sha256 = _sha256(
        evidence.get("request_sha256"), "receipt resource request_sha256"
    )
    return lease_id, resource_request_sha256


def _validate_process_evidence(
    value: Any, resource_request_sha256: str, lease_id: str
) -> None:
    evidence = _object(value, "receipt.decode_process")
    _exact_fields(evidence, _PROCESS_FIELDS, "receipt.decode_process")
    if evidence.get("status") != "completed" or evidence.get("returncode") != 0:
        raise AudioBeatAttachmentError("receipt decode process is not completed")
    _sha256(evidence.get("command_sha256"), "receipt command_sha256")
    started = _integer(
        evidence.get("started_at_ns"), "receipt process started_at_ns", 1, (1 << 63) - 1
    )
    completed = _integer(
        evidence.get("completed_at_ns"),
        "receipt process completed_at_ns",
        1,
        (1 << 63) - 1,
    )
    if completed < started:
        raise AudioBeatAttachmentError("receipt process timing is inconsistent")
    _sha256(evidence.get("log_sha256"), "receipt log_sha256")
    _integer(evidence.get("log_bytes"), "receipt log_bytes", 0, (1 << 63) - 1)
    if evidence.get("log_truncated") is not False:
        raise AudioBeatAttachmentError("receipt decode log must be complete")
    if evidence.get("lease_id") != lease_id:
        raise AudioBeatAttachmentError("receipt process lease identity differs")
    if (
        _sha256(
            evidence.get("request_sha256"), "receipt process request_sha256"
        )
        != resource_request_sha256
    ):
        raise AudioBeatAttachmentError("receipt process request identity differs")


def _validate_events(
    value: Any,
    *,
    duration: float,
    maximum: int,
) -> tuple[AudioBeatEvent, ...]:
    raw_events = _array(value, "beat_map.beats")
    if len(raw_events) > MAX_AUDIO_BEAT_DOCUMENT_EVENTS or len(raw_events) > maximum:
        raise AudioBeatAttachmentError("beat map event count exceeds its bound")
    events: list[AudioBeatEvent] = []
    previous = -1.0
    for index, raw in enumerate(raw_events):
        event = _object(raw, f"beat_map.beats[{index}]")
        _exact_fields(event, _EVENT_FIELDS, f"beat_map.beats[{index}]")
        time_value = _number(
            event.get("time"), f"beat_map.beats[{index}].time", 0.0, duration
        )
        if time_value <= previous:
            raise AudioBeatAttachmentError("beat map event times must be ordered and unique")
        previous = time_value
        strength = _number(
            event.get("strength"),
            f"beat_map.beats[{index}].strength",
            0.05,
            1.0,
        )
        bar = _integer(
            event.get("bar"), f"beat_map.beats[{index}].bar", 1, MAX_AUDIO_BEAT_DOCUMENT_EVENTS
        )
        beat = _integer(event.get("beat"), f"beat_map.beats[{index}].beat", 1, 4)
        if bar != index // 4 + 1 or beat != index % 4 + 1:
            raise AudioBeatAttachmentError("beat map bar/beat sequence is inconsistent")
        kind = event.get("kind")
        if kind not in {"downbeat", "strong", "beat"}:
            raise AudioBeatAttachmentError("beat map event kind is invalid")
        if (beat == 1) != (kind == "downbeat"):
            raise AudioBeatAttachmentError("beat map downbeat sequence is inconsistent")
        events.append(AudioBeatEvent(time_value, strength, bar, beat, str(kind)))
    return tuple(events)


def qualify_audio_beat_attachment(
    request: AudioBeatAttachmentRequest,
    pair: AudioBeatArtifactPairFacts,
) -> QualifiedAudioBeatAttachment:
    """Validate one exact CAS map/receipt pair against a resolved source."""

    if not isinstance(request, AudioBeatAttachmentRequest):
        raise TypeError("request must be AudioBeatAttachmentRequest")
    if not isinstance(pair, AudioBeatArtifactPairFacts):
        raise TypeError("pair must be AudioBeatArtifactPairFacts")
    beat_facts = pair.beat_map
    receipt_facts = pair.processing_receipt
    if beat_facts.artifact_id != request.beat_map_artifact_id:
        raise AudioBeatAttachmentError("beat map artifact identity differs from project")
    if receipt_facts.artifact_id != request.processing_receipt_artifact_id:
        raise AudioBeatAttachmentError("receipt artifact identity differs from project")
    if (
        beat_facts.media_type != AUDIO_BEAT_MAP_MEDIA_TYPE
        or receipt_facts.media_type != AUDIO_BEAT_RECEIPT_MEDIA_TYPE
        or beat_facts.producer != AUDIO_BEAT_ARTIFACT_PRODUCER
        or receipt_facts.producer != AUDIO_BEAT_ARTIFACT_PRODUCER
    ):
        raise AudioBeatAttachmentError("artifact pair type or producer is unqualified")
    # Content-addressed beat maps may retain their original creator; each receipt must name its own analysis.
    if beat_facts.parent_artifact_ids != (request.source_artifact_id,):
        raise AudioBeatAttachmentError("beat map source lineage differs")
    if receipt_facts.parent_artifact_ids != (beat_facts.artifact_id,):
        raise AudioBeatAttachmentError("receipt beat-map lineage differs")

    beat_map = _object(_json_clone(beat_facts.document, "beat map document"), "beat map")
    receipt = _object(
        _json_clone(receipt_facts.document, "beat receipt document"), "beat receipt"
    )
    _exact_fields(beat_map, _BEAT_MAP_FIELDS, "beat_map")
    if (
        beat_map.get("schema") != BEAT_MAP_SCHEMA
        or beat_map.get("engine_version") != BEAT_ANALYSIS_ENGINE_VERSION
        or beat_map.get("analysis_backend") != BEAT_ANALYSIS_BACKEND
        or beat_map.get("sample_rate") != BEAT_ANALYSIS_SAMPLE_RATE
        or beat_map.get("channels") != 1
        or beat_map.get("sample_format") != "f32le"
    ):
        raise AudioBeatAttachmentError("beat map fixed analysis contract differs")
    source = _object(beat_map.get("source"), "beat_map.source")
    _exact_fields(source, _BEAT_SOURCE_FIELDS, "beat_map.source")
    if source.get("mode") != "audio_clip":
        raise AudioBeatAttachmentError("beat map source mode is invalid")
    settings = _settings(source.get("analysis"), "beat_map.source.analysis")
    if beat_map.get("algorithm") != settings["algorithm"]:
        raise AudioBeatAttachmentError("beat map algorithm differs from settings")
    if source.get("artifact_id") != request.source_artifact_id:
        raise AudioBeatAttachmentError("beat map source artifact differs")
    if source.get("input_bytes") != request.source_size_bytes:
        raise AudioBeatAttachmentError("beat map source byte count differs")
    analysis_window = _number(
        source.get("analysis_window_seconds"),
        "beat_map.source.analysis_window_seconds",
        0.1,
        float(BEAT_ANALYSIS_MAX_SECONDS),
    )
    duration = _number(
        beat_map.get("duration"),
        "beat_map.duration",
        1.0 / BEAT_ANALYSIS_SAMPLE_RATE,
        float(BEAT_ANALYSIS_MAX_SECONDS),
    )
    if duration > analysis_window + (1.0 / BEAT_ANALYSIS_SAMPLE_RATE):
        raise AudioBeatAttachmentError("beat map duration exceeds its analysis window")
    estimated_bpm = _estimated_bpm(beat_map.get("estimated_bpm"), "beat_map.estimated_bpm")
    beat_count = _integer(
        beat_map.get("beat_count"),
        "beat_map.beat_count",
        0,
        MAX_AUDIO_BEAT_DOCUMENT_EVENTS,
    )
    truncated = _boolean(beat_map.get("truncated"), "beat_map.truncated")
    if truncated:
        raise AudioBeatAttachmentError("truncated beat maps are not render-qualified")
    streaming = _object(beat_map.get("streaming"), "beat_map.streaming")
    _exact_fields(streaming, _STREAMING_FIELDS, "beat_map.streaming")
    _integer(
        streaming.get("energy_frames"),
        "beat_map.streaming.energy_frames",
        1,
        100_000_000,
    )
    _integer(
        streaming.get("peak_pcm_buffer_samples"),
        "beat_map.streaming.peak_pcm_buffer_samples",
        1,
        10_000_000,
    )
    truncation = _object(beat_map.get("truncation"), "beat_map.truncation")
    _exact_fields(truncation, _TRUNCATION_FIELDS, "beat_map.truncation")
    if (
        truncation.get("beat_limit_reached") is not False
        or truncation.get("analysis_window_reached") is not False
    ):
        raise AudioBeatAttachmentError("beat map truncation evidence is not complete")
    events = _validate_events(
        beat_map.get("beats"), duration=duration, maximum=settings["max_beats"]
    )
    if beat_count != len(events):
        raise AudioBeatAttachmentError("beat map beat_count differs from events")

    _exact_fields(receipt, _RECEIPT_FIELDS, "receipt")
    if receipt.get("schema_version") != 1 or receipt.get("service") != "vme.beats":
        raise AudioBeatAttachmentError("beat receipt contract differs")
    operation_id = _identifier(
        receipt.get("operation_id"), "receipt.operation_id", opaque=True
    )
    if operation_id != receipt_facts.operation_id:
        raise AudioBeatAttachmentError("receipt operation identity differs")
    request_sha256 = _sha256(receipt.get("request_sha256"), "receipt.request_sha256")
    expected_request_sha256 = hashlib.sha256(
        _canonical_bytes(
            {
                "source_artifact_id": request.source_artifact_id,
                "settings": settings,
                "max_duration_seconds": analysis_window,
            },
            "beat request identity",
        )
    ).hexdigest()
    if request_sha256 != expected_request_sha256:
        raise AudioBeatAttachmentError("receipt request identity differs from beat map")
    if receipt.get("source_artifact_id") != request.source_artifact_id:
        raise AudioBeatAttachmentError("receipt source artifact differs")
    if receipt.get("beat_map_artifact_id") != beat_facts.artifact_id:
        raise AudioBeatAttachmentError("receipt beat map artifact differs")
    receipt_settings = _settings(receipt.get("settings"), "receipt.settings")
    if receipt_settings != settings:
        raise AudioBeatAttachmentError("receipt settings differ from beat map")
    summary = _object(receipt.get("analysis"), "receipt.analysis")
    _exact_fields(summary, _RECEIPT_ANALYSIS_FIELDS, "receipt.analysis")
    expected_summary = {
        "engine_version": BEAT_ANALYSIS_ENGINE_VERSION,
        "analysis_backend": BEAT_ANALYSIS_BACKEND,
        "frequency_focus": settings["frequency_focus"],
        "sample_rate": BEAT_ANALYSIS_SAMPLE_RATE,
        "duration": duration,
        "beat_count": beat_count,
        "estimated_bpm": estimated_bpm,
        "truncated": False,
    }
    if summary != expected_summary:
        raise AudioBeatAttachmentError("receipt analysis summary differs from beat map")
    lease_id, resource_request_sha256 = _validate_resource_evidence(
        receipt.get("outer_resource_activity")
    )
    _validate_process_evidence(
        receipt.get("decode_process"), resource_request_sha256, lease_id
    )
    if (
        receipt.get("h2_governed") is not True
        or not isinstance(receipt.get("contained"), bool)
        or receipt.get("cas_persisted") is not True
        or receipt.get("gpu_used") is not False
        or receipt.get("paths_exposed") is not False
    ):
        raise AudioBeatAttachmentError("receipt execution or path evidence differs")

    if request.source_out_time > duration + 0.05:
        raise AudioBeatAttachmentError("source clip duration exceeds the analyzed beat map")
    selected = tuple(
        event
        for event in events
        if request.source_in_time <= event.time < request.source_out_time
    )
    if not selected and not request.combined_events:
        raise AudioBeatAttachmentError("source clip has no qualified analyzed beat events")
    return QualifiedAudioBeatAttachment(
        source_id=request.source_id,
        mode=request.mode,
        source_clip_id=request.source_clip_id,
        source_track=request.source_track,
        source_media_id=request.source_media_id,
        source_artifact_id=request.source_artifact_id,
        source_size_bytes=request.source_size_bytes,
        source_timeline_start=request.source_timeline_start,
        source_in_time=request.source_in_time,
        source_out_time=request.source_out_time,
        beat_map_artifact_id=request.beat_map_artifact_id,
        processing_receipt_artifact_id=request.processing_receipt_artifact_id,
        analysis_operation_id=operation_id,
        analysis_request_sha256=request_sha256,
        map_duration=duration,
        offset=request.offset,
        events=selected,
    )


__all__ = [
    "AUDIO_BEAT_ARTIFACT_PRODUCER",
    "AUDIO_BEAT_MAP_MEDIA_TYPE",
    "AUDIO_BEAT_RECEIPT_MEDIA_TYPE",
    "AudioBeatArtifactFacts",
    "AudioBeatArtifactPairFacts",
    "AudioBeatAttachmentError",
    "AudioBeatAttachmentRequest",
    "AudioBeatEvent",
    "MAX_AUDIO_BEAT_ATTACHMENT_SOURCES",
    "MAX_AUDIO_BEAT_DOCUMENT_BYTES",
    "MAX_AUDIO_BEAT_DOCUMENT_EVENTS",
    "QualifiedAudioBeatAttachment",
    "collect_audio_beat_attachment_requests",
    "qualify_audio_beat_attachment",
    "validate_audio_track_beat_members",
]
