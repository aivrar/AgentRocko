"""Build editable VME productions from immutable Agent Rocko artifacts.

This is the useful assembly half of the donor VME full-video coordinator.  It
deliberately does not copy the donor's provider logins, local-path registry,
thread pool, or render process.  Omni, TTS, Comfy, and other producers first
publish media to the shared product artifact store; this module then creates a
bounded, path-free ``vme.project/1`` document for the existing VME authority.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
from collections.abc import Mapping
from typing import Any

from vme_core.bridge_render_contract import TRANSITION_PAIR_SCHEMA, TRANSITIONS

from .contract_spine.json_value import thaw_json_value
from .product_artifacts import ProductArtifactManifest, ProductArtifactStore
from .vme_project_store import MAX_VME_DURATION_SECONDS, empty_vme_project


VME_PRODUCTION_SCHEMA = "agent-rocko.vme.production/1"
MAX_VME_PRODUCTION_BYTES = 8 * 1024 * 1024
MAX_VME_PRODUCTION_SHOTS = 32
MAX_VME_PRODUCTION_AUDIO_TRACKS = 32

_ENTITY_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,95}$")
_OPAQUE_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/-]{0,255}$")
_PROJECT_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._ -]{0,95}$")
_MOTIONS = frozenset({"static", "push_in", "push_out", "pan_left", "pan_right"})
_LOOK_STRENGTHS = {
    "clean": 0.24,
    "cinematic": 0.62,
    "noir": 0.78,
    "dreamy": 0.46,
    "vintage": 0.52,
}
_AUDIO_ROLES = frozenset(
    {"score", "impact", "sound_design", "narration", "dialogue", "music", "other"}
)


def _canonical_clone(value: Any) -> tuple[Any, bytes]:
    try:
        encoded = json.dumps(
            thaw_json_value(value),
            ensure_ascii=False,
            allow_nan=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
    except (RecursionError, TypeError, ValueError) as exc:
        raise ValueError("production must contain finite JSON") from exc
    if not encoded or len(encoded) > MAX_VME_PRODUCTION_BYTES:
        raise ValueError("production exceeds its 8 MiB limit")
    return json.loads(encoded), encoded


def _fields(value: Mapping[str, Any], allowed: set[str], location: str) -> None:
    unexpected = sorted(set(value) - allowed)
    if unexpected:
        raise ValueError(f"{location} contains unsupported fields: {', '.join(unexpected)}")


def _text(
    value: Any,
    field: str,
    *,
    maximum: int,
    default: str | None = None,
    allow_empty: bool = False,
) -> str:
    if value is None and default is not None:
        value = default
    if not isinstance(value, str) or len(value) > maximum:
        raise ValueError(f"{field} must be text no longer than {maximum} characters")
    result = value.strip()
    if not result and not allow_empty:
        raise ValueError(f"{field} must not be empty")
    return result


def _entity(value: Any, field: str) -> str:
    if not isinstance(value, str) or _ENTITY_ID.fullmatch(value) is None:
        raise ValueError(f"{field} must be a bounded entity identifier")
    return value


def _optional_opaque(value: Any, field: str) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str) or _OPAQUE_ID.fullmatch(value) is None:
        raise ValueError(f"{field} must be a bounded opaque identifier")
    return value


def _number(
    value: Any,
    field: str,
    *,
    minimum: float,
    maximum: float,
    default: float | None = None,
) -> float:
    if value is None and default is not None:
        value = default
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{field} must be a number")
    result = float(value)
    if not math.isfinite(result) or not minimum <= result <= maximum:
        raise ValueError(f"{field} is outside its allowed range")
    return result


def _integer(
    value: Any,
    field: str,
    *,
    minimum: int,
    maximum: int,
    default: int,
) -> int:
    if value is None:
        value = default
    if isinstance(value, bool) or not isinstance(value, int) or not minimum <= value <= maximum:
        raise ValueError(f"{field} is outside its allowed range")
    return value


def _media_record(
    manifest: ProductArtifactManifest,
    media_id: str,
    display_name: str | None,
) -> dict[str, Any]:
    record: dict[str, Any] = {
        "media_id": media_id,
        "artifact_id": manifest.artifact_id,
        "sha256": manifest.sha256,
        "size_bytes": manifest.size_bytes,
        "media_type": manifest.media_type,
        "created_at_ns": manifest.created_at_ns,
        "status": "ready",
    }
    if display_name:
        record["display_name"] = display_name
    return record


def _points(property_name: str, values: list[tuple[float, float, str]]) -> dict[str, Any]:
    return {
        "property": property_name,
        "points": [
            {"time": round(time_value, 4), "value": value, "ease": ease}
            for time_value, value, ease in values
        ],
    }


def _visual_clip(
    *,
    clip_id: str,
    media_id: str,
    clip_type: str,
    start: float,
    duration: float,
    in_time: float,
    motion: str,
    look: str,
) -> dict[str, Any]:
    transform: dict[str, Any] = {"fit": "cover", "x": 0.5, "y": 0.5, "scale": 1.0}
    keyframes: list[dict[str, Any]] = []
    if motion == "push_in":
        keyframes.append(
            _points(
                "transform.scale",
                [(0.0, 1.0, "ease_in_out"), (duration, 1.09, "ease_in_out")],
            )
        )
    elif motion == "push_out":
        transform["scale"] = 1.09
        keyframes.append(
            _points(
                "transform.scale",
                [(0.0, 1.09, "ease_in_out"), (duration, 1.0, "ease_in_out")],
            )
        )
    elif motion == "pan_left":
        transform.update({"scale": 1.1, "x": 0.56})
        keyframes.append(
            _points(
                "transform.x",
                [(0.0, 0.56, "ease_in_out"), (duration, 0.44, "ease_in_out")],
            )
        )
    elif motion == "pan_right":
        transform.update({"scale": 1.1, "x": 0.44})
        keyframes.append(
            _points(
                "transform.x",
                [(0.0, 0.44, "ease_in_out"), (duration, 0.56, "ease_in_out")],
            )
        )
    return {
        "id": clip_id,
        "type": clip_type,
        "media_id": media_id,
        "timeline_start": round(start, 4),
        "duration": round(duration, 4),
        "in_time": round(in_time, 4),
        "out_time": round(in_time + duration, 4),
        "track": 0,
        "transform": transform,
        "keyframes": keyframes,
        "effects": [
            {
                "type": "cinematic",
                "enabled": True,
                "strength": _LOOK_STRENGTHS[look],
            },
            {
                "type": "vignette",
                "enabled": True,
                "strength": 0.16,
                "radius": 0.74,
            },
        ],
    }


def _text_clip(
    clip_id: str,
    text: str,
    start: float,
    duration: float,
    *,
    title: bool,
    height: int = 1080,
) -> dict[str, Any]:
    fade_end = max(0.5, duration - 0.45)
    y = 0.5 if title else 0.83
    return {
        "id": clip_id,
        "type": "text",
        "text": text,
        "timeline_start": round(start, 4),
        "duration": round(duration, 4),
        "track": 2,
        "text_style": {
            "font_family": "Impact",
            "font_size": max(8, round((58 if title else 38) * min(1.0, height / 1080))),
            "color": "#F4F8FF",
            "box": not title,
            "box_color": "#06101F",
            "align": "center",
            "valign": "middle",
            "stroke": True,
            "stroke_color": "#020812",
            "stroke_width": 2,
            "shadow": True,
        },
        "keyframes": [
            _points(
                "text.opacity",
                [
                    (0.0, 0.0, "linear"),
                    (min(0.35, duration / 4), 1.0, "ease_out"),
                    (fade_end, 1.0, "linear"),
                    (duration, 0.0, "ease_in"),
                ],
            ),
            _points(
                "text.scale",
                [(0.0, 0.97, "ease_out"), (duration, 1.025 if title else 1.0, "ease_in_out")],
            ),
            _points("text.x", [(0.0, 0.5, "linear"), (duration, 0.5, "linear")]),
            _points("text.y", [(0.0, y, "linear"), (duration, y, "linear")]),
        ],
    }


def _audio_clip(
    *,
    clip_id: str,
    media_id: str,
    start: float,
    duration: float,
    in_time: float,
    track: int,
    volume: float,
    fade_in: float,
    fade_out: float,
    normalize: bool,
) -> dict[str, Any]:
    clip: dict[str, Any] = {
        "id": clip_id,
        "type": "audio",
        "media_id": media_id,
        "timeline_start": round(start, 4),
        "duration": round(duration, 4),
        "in_time": round(in_time, 4),
        "out_time": round(in_time + duration, 4),
        "track": track,
        "volume": volume,
        "normalize_audio": normalize,
        "audio_quality": "neutral",
    }
    if fade_in > 0:
        clip["intro"] = {"type": "fade", "duration": round(min(fade_in, duration), 4)}
    if fade_out > 0:
        clip["outro"] = {"type": "fade", "duration": round(min(fade_out, duration), 4)}
    return clip


def _clip_type(manifest: ProductArtifactManifest, field: str) -> str:
    family = manifest.media_type.split("/", 1)[0].lower()
    if family not in {"image", "video"}:
        raise ValueError(f"{field} must identify an image or video artifact")
    return family


def build_vme_production_project(
    artifacts: ProductArtifactStore,
    production: Mapping[str, Any],
    *,
    project_name: str | None = None,
) -> dict[str, Any]:
    """Compile a bounded production plan into one editable, path-free project."""

    if not isinstance(artifacts, ProductArtifactStore):
        raise TypeError("artifacts must be a ProductArtifactStore")
    if not isinstance(production, Mapping):
        raise TypeError("production must be an object")
    source, encoded = _canonical_clone(dict(production))
    if not isinstance(source, dict):
        raise TypeError("production must be an object")
    _fields(
        source,
        {
            "schema",
            "title",
            "summary",
            "mood",
            "soundtrack_style",
            "source_operation_id",
            "source_job_id",
            "shots",
            "audio_tracks",
            "output",
            "background",
            "intro",
            "outro",
        },
        "production",
    )
    schema = source.get("schema", VME_PRODUCTION_SCHEMA)
    if schema != VME_PRODUCTION_SCHEMA:
        raise ValueError(f"production.schema must be {VME_PRODUCTION_SCHEMA}")
    title = _text(source.get("title"), "production.title", maximum=160)
    summary = _text(
        source.get("summary", ""),
        "production.summary",
        maximum=1200,
        allow_empty=True,
    )
    mood = _text(
        source.get("mood", ""),
        "production.mood",
        maximum=120,
        allow_empty=True,
    )
    soundtrack_style = _text(
        source.get("soundtrack_style", ""),
        "production.soundtrack_style",
        maximum=80,
        allow_empty=True,
    )
    source_operation_id = _optional_opaque(
        source.get("source_operation_id"), "production.source_operation_id"
    )
    source_job_id = _optional_opaque(source.get("source_job_id"), "production.source_job_id")

    raw_shots = source.get("shots")
    if (
        not isinstance(raw_shots, list)
        or not 1 <= len(raw_shots) <= MAX_VME_PRODUCTION_SHOTS
    ):
        raise ValueError(
            f"production.shots must contain 1 to {MAX_VME_PRODUCTION_SHOTS} shots"
        )
    raw_audio = source.get("audio_tracks", [])
    if not isinstance(raw_audio, list) or len(raw_audio) > MAX_VME_PRODUCTION_AUDIO_TRACKS:
        raise ValueError(
            "production.audio_tracks must be a bounded array of no more than "
            f"{MAX_VME_PRODUCTION_AUDIO_TRACKS} items"
        )

    output = source.get("output", {})
    if not isinstance(output, Mapping):
        raise ValueError("production.output must be an object")
    _fields(
        output,
        {"width", "height", "fps", "filename", "fit_mode", "scale_quality"},
        "production.output",
    )
    width = _integer(output.get("width"), "production.output.width", minimum=16, maximum=16_384, default=1920)
    height = _integer(output.get("height"), "production.output.height", minimum=16, maximum=16_384, default=1080)
    fps = _number(output.get("fps"), "production.output.fps", minimum=0.1, maximum=240.0, default=30.0)
    filename = _text(output.get("filename", "video.mp4"), "production.output.filename", maximum=255)
    if (
        filename in {".", ".."}
        or any(character in filename for character in "/\\\0\r\n")
    ):
        raise ValueError("production.output.filename must be a safe basename")
    fit_mode = _text(output.get("fit_mode", "fill"), "production.output.fit_mode", maximum=20)
    if fit_mode not in {"auto", "fill", "fit", "cover", "contain"}:
        raise ValueError("production.output.fit_mode is unsupported")
    scale_quality = _text(
        output.get("scale_quality", "lanczos"),
        "production.output.scale_quality",
        maximum=20,
    )
    if scale_quality not in {"fast", "bilinear", "bicubic", "lanczos", "spline"}:
        raise ValueError("production.output.scale_quality is unsupported")

    project = empty_vme_project()
    # Persistence assigns its own timestamp.  Excluding the construction time
    # keeps repeated production_create calls byte-identical for idempotency.
    project.pop("updated_at", None)
    if project_name is not None:
        normalized_name = _text(project_name, "project_name", maximum=96)
        if _PROJECT_NAME.fullmatch(normalized_name) is None:
            raise ValueError("project_name contains unsupported characters")
        project["name"] = normalized_name
    project["output"].update(
        {
            "width": width,
            "height": height,
            "fps": fps,
            "filename": filename,
            "fit_mode": fit_mode,
            "scale_quality": scale_quality,
            "fps_interpolation": "off",
            "auto_download_models": False,
        }
    )

    background = source.get("background", {})
    if not isinstance(background, Mapping):
        raise ValueError("production.background must be an object")
    _fields(background, {"color", "opacity"}, "production.background")
    color = _text(background.get("color", "#020712"), "production.background.color", maximum=16)
    if re.fullmatch(r"#[0-9A-Fa-f]{6}", color) is None:
        raise ValueError("production.background.color must be a six-digit hex color")
    background_opacity = _number(
        background.get("opacity"),
        "production.background.opacity",
        minimum=0.0,
        maximum=1.0,
        default=1.0,
    )
    project["timeline"]["background"].update(
        {"color": color.upper(), "opacity": background_opacity}
    )

    media_by_artifact: dict[str, str] = {}
    media_records: list[dict[str, Any]] = []
    clips: list[dict[str, Any]] = []
    visual_clips: list[dict[str, Any]] = []
    transitions: list[dict[str, Any]] = []
    plan_shots: list[dict[str, Any]] = []
    warnings: list[str] = []
    used_ids: set[str] = {"production-title"}

    def unique_id(requested: Any, fallback: str, field: str) -> str:
        value = _entity(requested if requested is not None else fallback, field)
        if value in used_ids:
            raise ValueError(f"{field} duplicates another production entity id")
        used_ids.add(value)
        return value

    def register(
        manifest: ProductArtifactManifest,
        *,
        fallback: str,
        display_name: str | None,
    ) -> str:
        current = media_by_artifact.get(manifest.artifact_id)
        if current is not None:
            return current
        media_id = fallback
        serial = 2
        occupied = {item["media_id"] for item in media_records}
        while media_id in occupied:
            suffix = f"-{serial}"
            media_id = fallback[: 96 - len(suffix)] + suffix
            serial += 1
        media_records.append(_media_record(manifest, media_id, display_name))
        media_by_artifact[manifest.artifact_id] = media_id
        return media_id

    cursor = 0.0
    for index, raw in enumerate(raw_shots):
        location = f"production.shots[{index}]"
        if not isinstance(raw, Mapping):
            raise ValueError(f"{location} must be an object")
        _fields(
            raw,
            {
                "id",
                "artifact_id",
                "display_name",
                "duration",
                "in_time",
                "caption",
                "narration",
                "prompt",
                "transition",
                "transition_duration",
                "motion",
                "look",
            },
            location,
        )
        shot_id = unique_id(raw.get("id"), f"shot-{index + 1:02d}", f"{location}.id")
        artifact_id = _text(raw.get("artifact_id"), f"{location}.artifact_id", maximum=71)
        manifest = artifacts.verify(artifact_id)
        clip_type = _clip_type(manifest, f"{location}.artifact_id")
        display_name = _text(
            raw.get("display_name", ""),
            f"{location}.display_name",
            maximum=255,
            allow_empty=True,
        )
        duration = _number(
            raw.get("duration"),
            f"{location}.duration",
            minimum=1.0,
            maximum=600.0,
        )
        in_time = _number(
            raw.get("in_time"),
            f"{location}.in_time",
            minimum=0.0,
            maximum=MAX_VME_DURATION_SECONDS,
            default=0.0,
        )
        if cursor + duration > MAX_VME_DURATION_SECONDS:
            raise ValueError("production duration exceeds the VME 24-hour limit")
        caption = _text(
            raw.get("caption", ""),
            f"{location}.caption",
            maximum=240,
            allow_empty=True,
        )
        narration = _text(
            raw.get("narration", ""),
            f"{location}.narration",
            maximum=600,
            allow_empty=True,
        )
        prompt = _text(
            raw.get("prompt", ""),
            f"{location}.prompt",
            maximum=4000,
            allow_empty=True,
        )
        motion = _text(raw.get("motion", "push_in"), f"{location}.motion", maximum=20)
        if motion not in _MOTIONS:
            raise ValueError(f"{location}.motion is unsupported; choose one of: {', '.join(sorted(_MOTIONS))}")
        look = _text(raw.get("look", "cinematic"), f"{location}.look", maximum=20)
        if look not in _LOOK_STRENGTHS:
            raise ValueError(f"{location}.look is unsupported")
        transition = _text(
            raw.get("transition", "cut" if index == 0 else "dissolve"),
            f"{location}.transition",
            maximum=32,
        ).lower()
        if transition not in TRANSITIONS:
            raise ValueError(f"{location}.transition is unsupported")
        transition_duration = _number(
            raw.get("transition_duration"),
            f"{location}.transition_duration",
            minimum=0.04,
            maximum=5.0,
            default=0.75,
        )
        media_id = register(
            manifest,
            fallback=f"media-{index + 1:02d}",
            display_name=display_name or None,
        )
        visual = _visual_clip(
            clip_id=shot_id,
            media_id=media_id,
            clip_type=clip_type,
            start=cursor,
            duration=duration,
            in_time=in_time,
            motion=motion,
            look=look,
        )
        clips.append(visual)
        visual_clips.append(visual)
        if index > 0 and transition != "cut":
            previous = visual_clips[-2]
            effective = min(
                transition_duration,
                float(previous["duration"]) * 0.2,
                duration * 0.2,
            )
            if effective >= 0.04:
                transitions.append(
                    {
                        "schema": TRANSITION_PAIR_SCHEMA,
                        "from_clip_id": previous["id"],
                        "to_clip_id": visual["id"],
                        "type": transition,
                        "duration": round(effective, 4),
                    }
                )
            else:
                warnings.append(
                    f"Transition into {shot_id} became a cut because its bounded window was too short"
                )
        plan_shots.append(
            {
                "id": shot_id,
                "artifact_id": manifest.artifact_id,
                "duration": round(duration, 4),
                "caption": caption,
                "narration": narration,
                "prompt": prompt,
                "transition": transition,
                "motion": motion,
                "look": look,
            }
        )
        cursor += duration

    total = round(cursor, 4)
    title_duration = min(3.2, max(1.0, total / 5))
    title_start = min(0.2, max(0.0, total - title_duration))
    title_duration = min(title_duration, total - title_start)
    clips.append(_text_clip("production-title", title, title_start, title_duration, title=True, height=height))
    text_cursor = title_start + title_duration
    shot_start = 0.0
    for shot in plan_shots:
        duration = float(shot["duration"])
        caption = str(shot["caption"])
        if caption:
            requested_start = shot_start + min(0.25, duration / 8)
            start = max(requested_start, text_cursor + 0.05)
            available = shot_start + duration - start
            if available < 0.75:
                warnings.append(
                    f"Skipped caption for {shot['id']} because its shot had no non-overlapping text window"
                )
            else:
                raw_caption_id = f"caption-{shot['id']}"
                if len(raw_caption_id) > 96:
                    digest = hashlib.sha256(str(shot["id"]).encode("utf-8")).hexdigest()[:16]
                    raw_caption_id = f"caption-{str(shot['id'])[:71]}-{digest}"
                caption_id = unique_id(
                    raw_caption_id,
                    raw_caption_id,
                    f"caption for {shot['id']}",
                )
                caption_duration = min(3.0, max(0.75, duration - 0.2), available)
                clips.append(
                    _text_clip(
                        caption_id,
                        caption,
                        start,
                        caption_duration,
                        title=False,
                        height=height,
                    )
                )
                text_cursor = start + caption_duration
        shot_start += duration

    tracks: list[dict[str, Any]] = [
        {"track": 0, "type": "video", "name": "Picture"},
        {"track": 1, "type": "audio", "name": "Audio"},
        {"track": 2, "type": "text", "name": "Titles and Captions"},
    ]
    plan_audio: list[dict[str, Any]] = []
    for index, raw in enumerate(raw_audio):
        location = f"production.audio_tracks[{index}]"
        if not isinstance(raw, Mapping):
            raise ValueError(f"{location} must be an object")
        _fields(
            raw,
            {
                "id",
                "artifact_id",
                "display_name",
                "start",
                "duration",
                "in_time",
                "volume",
                "role",
                "fade_in",
                "fade_out",
                "normalize",
            },
            location,
        )
        clip_id = unique_id(raw.get("id"), f"audio-{index + 1:02d}", f"{location}.id")
        artifact_id = _text(raw.get("artifact_id"), f"{location}.artifact_id", maximum=71)
        manifest = artifacts.verify(artifact_id)
        if manifest.media_type.split("/", 1)[0].lower() != "audio":
            raise ValueError(f"{location}.artifact_id must identify an audio artifact")
        display_name = _text(
            raw.get("display_name", ""),
            f"{location}.display_name",
            maximum=255,
            allow_empty=True,
        )
        start = _number(
            raw.get("start"),
            f"{location}.start",
            minimum=0.0,
            maximum=MAX_VME_DURATION_SECONDS,
            default=0.0,
        )
        duration = _number(
            raw.get("duration"),
            f"{location}.duration",
            minimum=0.01,
            maximum=MAX_VME_DURATION_SECONDS,
        )
        if start + duration > MAX_VME_DURATION_SECONDS:
            raise ValueError(f"{location} exceeds the VME 24-hour limit")
        in_time = _number(
            raw.get("in_time"),
            f"{location}.in_time",
            minimum=0.0,
            maximum=MAX_VME_DURATION_SECONDS,
            default=0.0,
        )
        volume = _number(
            raw.get("volume"),
            f"{location}.volume",
            minimum=0.0,
            maximum=4.0,
            default=1.0,
        )
        role = _text(raw.get("role", "other"), f"{location}.role", maximum=32)
        if role not in _AUDIO_ROLES:
            raise ValueError(f"{location}.role is unsupported; choose one of: {', '.join(sorted(_AUDIO_ROLES))}")
        normalize = raw.get("normalize", False)
        if type(normalize) is not bool:
            raise ValueError(f"{location}.normalize must be boolean")
        fade_in = _number(
            raw.get("fade_in"),
            f"{location}.fade_in",
            minimum=0.0,
            maximum=60.0,
            default=0.0,
        )
        fade_out = _number(
            raw.get("fade_out"),
            f"{location}.fade_out",
            minimum=0.0,
            maximum=60.0,
            default=0.0,
        )
        media_id = register(
            manifest,
            fallback=f"audio-media-{index + 1:02d}",
            display_name=display_name or None,
        )
        track = 10 + index
        tracks.append(
            {
                "track": track,
                "type": "audio",
                "name": (display_name or role.replace("_", " ").title())[:96],
                "volume": 1.0,
            }
        )
        clips.append(
            _audio_clip(
                clip_id=clip_id,
                media_id=media_id,
                start=start,
                duration=duration,
                in_time=in_time,
                track=track,
                volume=volume,
                fade_in=fade_in,
                fade_out=fade_out,
                normalize=normalize,
            )
        )
        plan_audio.append(
            {
                "id": clip_id,
                "artifact_id": manifest.artifact_id,
                "start": round(start, 4),
                "duration": round(duration, 4),
                "role": role,
                "volume": volume,
            }
        )

    def endpoint(name: str, default_type: str, default_duration: float) -> dict[str, Any]:
        raw = source.get(name, {})
        if not isinstance(raw, Mapping):
            raise ValueError(f"production.{name} must be an object")
        _fields(raw, {"type", "duration"}, f"production.{name}")
        transition_type = _text(
            raw.get("type", default_type), f"production.{name}.type", maximum=32
        ).lower()
        if transition_type not in {"cut", "fade", "fadeblack", "fadewhite"}:
            raise ValueError(f"production.{name}.type is unsupported")
        duration = _number(
            raw.get("duration"),
            f"production.{name}.duration",
            minimum=0.04,
            maximum=5.0,
            default=default_duration,
        )
        return {"type": transition_type, "duration": round(min(duration, total), 4)}

    project["media_bin"] = media_records
    project["timeline"].update(
        {
            "clips": clips,
            "transitions": [],
            "transition_pairs": transitions,
            "tracks": tracks,
            "intro": endpoint("intro", "fadeblack", min(0.8, max(0.04, total / 6))),
            "outro": endpoint("outro", "fadeblack", min(1.1, max(0.04, total / 5))),
            "beat_sources": [],
            "beat_reactors": [],
        }
    )
    project["production"] = {
        "schema": VME_PRODUCTION_SCHEMA,
        "source": "agent-rocko",
        "plan_sha256": hashlib.sha256(encoded).hexdigest(),
        "source_operation_id": source_operation_id,
        "source_job_id": source_job_id,
        "title": title,
        "summary": summary,
        "mood": mood,
        "soundtrack_style": soundtrack_style,
        "duration_seconds": total,
        "shots": plan_shots,
        "audio_tracks": plan_audio,
    }
    return {
        "project": project,
        "summary": {
            "schema": VME_PRODUCTION_SCHEMA,
            "plan_sha256": project["production"]["plan_sha256"],
            "duration_seconds": total,
            "shot_count": len(plan_shots),
            "audio_track_count": len(plan_audio),
            "transition_count": len(transitions),
            "media_count": len(media_records),
        },
        "warnings": warnings,
    }


__all__ = [
    "MAX_VME_PRODUCTION_AUDIO_TRACKS",
    "MAX_VME_PRODUCTION_BYTES",
    "MAX_VME_PRODUCTION_SHOTS",
    "VME_PRODUCTION_SCHEMA",
    "build_vme_production_project",
]
