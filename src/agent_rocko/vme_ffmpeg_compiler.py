"""Pure, path-private VME project-to-FFmpeg compiler.

The compiler owns syntax.  Callers supply an AR project, verified private CAS
paths, and trusted probe facts; they never supply FFmpeg arguments or filter
expressions.  Compilation performs no subprocess, GPU, network, or filesystem
write.  Text payloads are returned as bounded auxiliary files for a managed
runtime to materialize immediately before execution.
"""

from __future__ import annotations

import copy
import hashlib
import json
import math
import re
import textwrap
from collections.abc import Mapping
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from .vme_graphics import GRAPHIC_TEMPLATES
from .vme_track_mix import apply_track_mix
from .vme_video_encoders import VideoEncoding, encoding_controls
from vme_core import bridge_anim
from .vme_background import (
    BACKGROUND_ANIMATIONS, BACKGROUND_CURVES, BACKGROUND_PATTERNS,
    compile_background_source,
)
from .vme_tts_sidecars import collect_vme_tts_sidecars
from vme_core.audio_beat_attachments import QualifiedAudioBeatAttachment
from vme_core.bridge_render_contract import (
    QUALIFIED_ACCELERATION_MODES,
    QUALIFIED_FPS_INTERPOLATION_MODES,
    QUALIFIED_SCALE_QUALITY_MODES,
    plan_transitions,
    validate_render_output_modes,
)
from vme_core.manual_beat_reactors import (
    MAX_ANALYZED_BEAT_EVENTS_PER_CLIP,
    MANUAL_BEAT_EFFECT_TARGETS,
    MANUAL_BEAT_ORDERED_EFFECT_TARGETS,
    MANUAL_BEAT_PRESETS,
    MANUAL_BEAT_TARGETS,
    MAX_MANUAL_BEAT_BINDINGS,
    MAX_MANUAL_BEAT_BINDINGS_PER_CLIP,
    MAX_MANUAL_BEAT_EXPRESSION_CHARS,
    MAX_MANUAL_BEAT_REACTOR_FANOUT,
    MAX_MANUAL_BEAT_REACTORS,
    MAX_MANUAL_BEAT_REACTORS_PER_CLIP,
    MAX_MANUAL_BEAT_SOURCES,
    MAX_MANUAL_BEAT_TARGETS_PER_REACTOR,
    ManualBeatClipProjection,
    ManualBeatReactorError,
    compile_manual_beat_reactor_plan,
)


VME_FFMPEG_PLAN_SCHEMA_VERSION = 1
MAX_VME_FILTER_GRAPH_CHARS = 4 * 1024 * 1024
MAX_VME_AUXILIARY_BYTES = 2 * 1024 * 1024

_HEX_COLOR = re.compile(r"^#[0-9A-Fa-f]{6}$")
_FONT_FAMILY = re.compile(r"^[A-Za-z0-9 ._-]{1,80}$")
_BLEND_MODES = frozenset(
    {"normal", "multiply", "screen", "overlay", "darken", "lighten"}
)
_CAMERA_EFFECTS = frozenset({
    "camera_push_in", "camera_push_out", "camera_pan_left", "camera_pan_right",
    "camera_pan_up", "camera_pan_down", "camera_shake",
})
_SUPPORTED_EFFECTS = frozenset(
    {
        *_CAMERA_EFFECTS,
        "blur",
        "brightness_contrast",
        "chromatic_aberration",
        "cinematic",
        "edge_detect",
        "echo_trails",
        "emboss",
        "exposure",
        "film_cool",
        "film_warm",
        "gamma",
        "glitch",
        "glow",
        "grain",
        "grayscale",
        "hue_shift",
        "invert",
        "key_color",
        "lens_distortion",
        "light_flash",
        "matte",
        "mirror",
        "pixelate",
        "posterize",
        "rgb_jitter",
        "saturate",
        "scanlines",
        "sepia",
        "sharpen",
        "strobe",
        "temperature",
        "vhs_damage",
        "vignette",
        "zoom_blur",
    }
)
_KEY_COLOR_FIELDS = frozenset(
    {
        "type",
        "enabled",
        "strength",
        "key_mode",
        "color",
        "similarity",
        "blend",
        "spill_suppression",
    }
)
_KEY_COLOR_MODES = frozenset({"transparent", "invert", "matte", "inverse_matte"})
_GRADE_EFFECT_PROPERTIES = frozenset({
    "brightness_contrast.strength", "exposure.strength", "saturate.strength", "hue_shift.strength",
})
_KEY_COLOR_CLIP_ANIMATION = frozenset({
    "opacity", "transform.opacity", "transform.x", "transform.y", *_GRADE_EFFECT_PROPERTIES,
})
_KEY_COLOR_BEAT_TARGETS = frozenset({
    "opacity", "transform.opacity", "transform.x", "transform.y",
})
_ANIMATED_EFFECT_PROPERTIES = frozenset({
    "light_flash.strength", "vignette.strength", "strobe.rate", "strobe.strength",
    "zoom_blur.zoom", "zoom_blur.strength",
    "glow.glow_intensity", "glow.strength",
    "camera_push_in.strength", "camera_push_out.strength", "camera_shake.strength",
    "chromatic_aberration.strength",
    "chromatic_aberration.offset", "chromatic_aberration.angle",
    "blur.strength", "grain.strength", "pixelate.strength",
    "glitch.strength", "vhs_damage.strength", "rgb_jitter.strength",
    "echo_trails.strength",
    *_GRADE_EFFECT_PROPERTIES,
})
_SUPPORTED_KEYFRAMES = frozenset(
    {
        "opacity",
        "text.opacity",
        "text.rotation",
        "text.scale",
        "text.x",
        "text.y",
        "transform.opacity",
        "transform.anchor_x",
        "transform.anchor_y",
        "transform.rotation",
        "transform.scale",
        "transform.scale_x",
        "transform.scale_y",
        "transform.x",
        "transform.y",
        *_ANIMATED_EFFECT_PROPERTIES,
    }
)


class VmeFfmpegCompileError(ValueError):
    """The project cannot be represented by the qualified compiler."""


class VmeSourceDurationError(VmeFfmpegCompileError):
    """A clip requests source content past the verified media duration."""

    def __init__(self, clip_id: str, source_end: float, duration: float):
        self.clip_id = clip_id
        self.required_source_seconds = source_end
        self.available_source_seconds = duration
        super().__init__(f"clip {clip_id} exceeds its probed media duration")


def referenced_vme_media_ids(project: Mapping[str, Any]) -> tuple[str, ...]:
    """Return non-text media identities in deterministic first-use order.

    A VME media bin is a reusable project inventory, not an instruction to
    open every artifact during each render.  Keeping this selection pure lets
    preflight and execution agree exactly on the private inputs they need.
    """

    if not isinstance(project, Mapping):
        raise TypeError("project must be an object")
    timeline = project.get("timeline")
    if not isinstance(timeline, Mapping):
        raise VmeFfmpegCompileError("project timeline must be an object")
    clips = timeline.get("clips")
    if not isinstance(clips, list):
        raise VmeFfmpegCompileError("timeline clips must be an array")
    result: list[str] = []
    seen: set[str] = set()
    for index, clip in enumerate(clips):
        if not isinstance(clip, Mapping):
            raise VmeFfmpegCompileError(f"timeline clip {index} must be an object")
        if clip.get("type") == "text":
            continue
        if isinstance(clip.get("placeholder"), Mapping) and clip["placeholder"].get("state") == "pending":
            raise VmeFfmpegCompileError(
                f"timeline clip {index} is unresolved; relink its media and confirm its duration before rendering"
            )
        media_id = clip.get("media_id")
        if not isinstance(media_id, str) or not media_id:
            raise VmeFfmpegCompileError(
                f"non-text timeline clip {index} has no media identity"
            )
        if media_id not in seen:
            seen.add(media_id)
            result.append(media_id)
    return tuple(result)


@dataclass(frozen=True, slots=True)
class VmeMediaProbe:
    """Trusted stream facts obtained by the bounded render runtime."""

    artifact_id: str
    has_video: bool
    has_audio: bool
    width: int
    height: int
    duration_seconds: float | None
    fps: float | None

    @classmethod
    def from_mapping(cls, value: Mapping[str, Any]) -> "VmeMediaProbe":
        if not isinstance(value, Mapping):
            raise TypeError("media probe must be an object")
        artifact_id = value.get("artifact_id")
        if not isinstance(artifact_id, str) or not re.fullmatch(
            r"sha256:[0-9a-f]{64}", artifact_id
        ):
            raise VmeFfmpegCompileError("media probe artifact_id is invalid")
        has_video = value.get("has_video")
        has_audio = value.get("has_audio")
        if not isinstance(has_video, bool) or not isinstance(has_audio, bool):
            raise VmeFfmpegCompileError("media probe stream flags must be booleans")
        width = _integer(value.get("width", 0), "media probe width", 0, 65_536)
        height = _integer(value.get("height", 0), "media probe height", 0, 65_536)
        if has_video and (width < 1 or height < 1):
            raise VmeFfmpegCompileError("video probe requires positive dimensions")
        duration = value.get("duration_seconds")
        if duration is not None:
            duration = _number(duration, "media probe duration", 0.001, 172_800.0)
        fps = value.get("fps")
        if fps is not None:
            fps = _number(fps, "media probe fps", 0.001, 1_000.0)
        return cls(artifact_id, has_video, has_audio, width, height, duration, fps)


@dataclass(frozen=True, slots=True)
class VmeAuxiliaryFile:
    token: str
    filename: str
    content: bytes


@dataclass(frozen=True, slots=True)
class VmeFfmpegPlan:
    """Private executable plan plus a content-safe public descriptor."""

    arguments: tuple[str, ...]
    filter_complex: str
    auxiliary_files: tuple[VmeAuxiliaryFile, ...]
    required_file_bindings: tuple[tuple[str, str], ...]
    # Positional FFmpeg inputs may repeat an artifact for independent clip
    # trims. Immutable dependency lineage is deduplicated separately so
    # non-media control artifacts never corrupt ``-i`` indexes.
    input_artifact_ids: tuple[str, ...]
    dependency_artifact_ids: tuple[str, ...]
    duration_seconds: float
    transition_count: int
    visual_layer_count: int
    audio_layer_count: int
    text_layer_count: int
    manual_beat_source_count: int
    manual_beat_reactor_count: int
    manual_beat_enabled_reactor_count: int
    manual_beat_applied_reactor_count: int
    manual_beat_target_binding_count: int
    analyzed_beat_source_count: int
    analyzed_beat_reactor_count: int
    analyzed_beat_enabled_reactor_count: int
    analyzed_beat_applied_reactor_count: int
    analyzed_beat_target_binding_count: int
    analyzed_beat_selected_event_count: int
    beat_echo_instance_count: int
    plan_sha256: str
    encoding: VideoEncoding = VideoEncoding()
    estimated_ram_bytes: int = 0

    def with_encoding(self, encoding: VideoEncoding) -> "VmeFfmpegPlan":
        if not isinstance(encoding, VideoEncoding):
            raise TypeError("Encoding must be a host-qualified selection")
        start = self.arguments.index("-c:v")
        end = self.arguments.index("-pix_fmt", start)
        identity = json.dumps({"compiled_plan": self.plan_sha256, "encoding": encoding.as_dict()}, sort_keys=True).encode()
        return replace(self, arguments=(*self.arguments[:start], *encoding.arguments(), *self.arguments[end:]),
                       encoding=encoding, plan_sha256=hashlib.sha256(identity).hexdigest())

    def materialize_arguments(
        self, auxiliary_paths: Mapping[str, str | Path]
    ) -> tuple[str, ...]:
        """Bind compiler tokens to managed paths without exposing syntax to callers."""

        auxiliary_tokens = {item.token for item in self.auxiliary_files}
        if set(auxiliary_paths) != auxiliary_tokens:
            raise VmeFfmpegCompileError(
                "auxiliary path bindings must exactly match the compiled plan"
            )
        bindings = {token: path for token, path in self.required_file_bindings}
        bindings.update({token: str(path) for token, path in auxiliary_paths.items()})
        arguments = list(self.arguments)
        for token in sorted(bindings):
            raw_path = bindings[token]
            if not raw_path or "\x00" in raw_path:
                raise VmeFfmpegCompileError("compiled file binding is invalid")
            replacement = _escape_filter_path_token(raw_path)
            arguments = [value.replace(token, replacement) for value in arguments]
        if any(token in value for token in bindings for value in arguments):
            raise VmeFfmpegCompileError("a compiled file token was not materialized")
        return tuple(arguments)

    def public_descriptor(self) -> dict[str, Any]:
        return {
            "schema_version": VME_FFMPEG_PLAN_SCHEMA_VERSION,
            "plan_sha256": self.plan_sha256,
            "estimated_ram_bytes": self.estimated_ram_bytes,
            "filter_complex_sha256": hashlib.sha256(
                self.filter_complex.encode("utf-8")
            ).hexdigest(),
            "filter_complex_chars": len(self.filter_complex),
            "input_artifact_ids": list(self.input_artifact_ids),
            "input_count": len(self.input_artifact_ids),
            "dependency_artifact_ids": list(self.dependency_artifact_ids),
            "dependency_count": len(self.dependency_artifact_ids),
            "duration_seconds": self.duration_seconds,
            "transition_count": self.transition_count,
            "visual_layer_count": self.visual_layer_count,
            "audio_layer_count": self.audio_layer_count,
            "text_layer_count": self.text_layer_count,
            "manual_beat_source_count": self.manual_beat_source_count,
            "manual_beat_reactor_count": self.manual_beat_reactor_count,
            "manual_beat_enabled_reactor_count": self.manual_beat_enabled_reactor_count,
            "manual_beat_applied_reactor_count": self.manual_beat_applied_reactor_count,
            "manual_beat_target_binding_count": self.manual_beat_target_binding_count,
            "analyzed_beat_source_count": self.analyzed_beat_source_count,
            "analyzed_beat_reactor_count": self.analyzed_beat_reactor_count,
            "analyzed_beat_enabled_reactor_count": (
                self.analyzed_beat_enabled_reactor_count
            ),
            "analyzed_beat_applied_reactor_count": (
                self.analyzed_beat_applied_reactor_count
            ),
            "analyzed_beat_target_binding_count": (
                self.analyzed_beat_target_binding_count
            ),
            "analyzed_beat_selected_event_count": (
                self.analyzed_beat_selected_event_count
            ),
            "auxiliary_file_count": len(self.auxiliary_files),
            "required_file_binding_count": len(self.required_file_bindings),
            "encoder": self.encoding.encoder,
            "audio_encoder": "aac",
            "gpu_required": self.encoding.device_uuid is not None,
            "encoding": self.encoding.as_dict(),
            "executes_ffmpeg": False,
            "source_paths_exposed": False,
            "accepts_ffmpeg_arguments": False,
            "accepts_filter_expressions": False,
        }


def _number(value: Any, field: str, minimum: float, maximum: float) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise VmeFfmpegCompileError(f"{field} must be numeric")
    result = float(value)
    if not math.isfinite(result) or not minimum <= result <= maximum:
        raise VmeFfmpegCompileError(f"{field} is outside its supported range")
    return result


def _integer(value: Any, field: str, minimum: int, maximum: int) -> int:
    if (
        isinstance(value, bool)
        or not isinstance(value, int)
        or not minimum <= value <= maximum
    ):
        raise VmeFfmpegCompileError(f"{field} is outside its supported range")
    return value


def _bounded(value: Any, default: float, minimum: float, maximum: float) -> float:
    try:
        result = float(value)
    except (TypeError, ValueError):
        result = default
    if not math.isfinite(result):
        result = default
    return max(minimum, min(maximum, result))


def _fmt(value: float) -> str:
    return f"{float(value):.6f}".rstrip("0").rstrip(".") or "0"


def _canonical(value: Any) -> bytes:
    try:
        return json.dumps(
            value,
            ensure_ascii=False,
            allow_nan=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
    except (RecursionError, TypeError, ValueError) as exc:
        raise VmeFfmpegCompileError(
            "VME compiler input must contain finite JSON"
        ) from exc


def _clip_duration(clip: Mapping[str, Any]) -> float:
    start = _bounded(clip.get("in_time", clip.get("start", 0.0)), 0.0, 0.0, 86_400.0)
    raw_end = clip.get("out_time", clip.get("end"))
    if raw_end is not None:
        end = _number(raw_end, "clip out_time", 0.0, 86_400.0)
        if end <= start:
            raise VmeFfmpegCompileError("clip out_time must exceed in_time")
        return end - start
    return _number(clip.get("duration"), "clip duration", 0.001, 86_400.0)


def _clip_start(clip: Mapping[str, Any]) -> float:
    return _number(
        clip.get("timeline_start", clip.get("start_at", 0.0)),
        "clip timeline_start",
        0.0,
        86_400.0,
    )


def _clip_in(clip: Mapping[str, Any]) -> float:
    return _number(
        clip.get("in_time", clip.get("start", 0.0)), "clip in_time", 0.0, 86_400.0
    )


def _keyframe_points(
    clip: Mapping[str, Any], property_name: str
) -> list[dict[str, Any]]:
    group = bridge_anim.find_keyframe_group(clip.get("keyframes", []), property_name)
    if not isinstance(group, dict) or not isinstance(group.get("points"), list):
        return []
    return [dict(item) for item in group["points"] if isinstance(item, Mapping)]


def _effect_identity(effect: Mapping[str, Any]) -> str:
    return bridge_anim.normalize_effect_id(
        effect.get("effect_id", effect.get("effectId", effect.get("id", "")))
    )


def _animated_effect_group(
    clip: Mapping[str, Any], effect: Mapping[str, Any], property_name: str | None = None,
) -> Mapping[str, Any] | None:
    property_name = property_name or str(effect.get("type", "")).lower() + ".strength"
    if property_name not in _ANIMATED_EFFECT_PROPERTIES:
        return None
    groups = clip.get("keyframes") or []
    identity = _effect_identity(effect)
    return (bridge_anim.find_keyframe_group(groups, property_name, identity)
            or (bridge_anim.find_keyframe_group(groups, property_name) if identity else None))


def _validate_animated_effect_groups(clip: Mapping[str, Any]) -> None:
    """Fail closed on ambiguous identity and numeric curves before normalization."""
    groups = clip.get("keyframes") or []
    animated = [group for group in groups if isinstance(group, Mapping)
                and str(group.get("property", "")).lower() in _ANIMATED_EFFECT_PROPERTIES]
    if not animated:
        return
    if clip.get("type") not in {"image", "video"}:
        raise VmeFfmpegCompileError("effect keyframes require a visual clip")
    if len(groups) > bridge_anim.MAX_KEYFRAME_GROUPS:
        raise VmeFfmpegCompileError("clip keyframe groups exceed 64")
    duration = _clip_duration(clip)
    effects = [*(clip.get("track_effects") or []), *(clip.get("effects") or [])]
    claimed: set[tuple[int, str]] = set()
    for group in animated:
        property_name = str(group["property"]).lower()
        wanted = group.get("effect_id", group.get("effectId", ""))
        if not isinstance(wanted, str) or wanted != bridge_anim.normalize_effect_id(wanted):
            raise VmeFfmpegCompileError("effect keyframe identity must be a canonical ID up to 96 characters")
        candidates = [index for index, effect in enumerate(effects)
                      if isinstance(effect, Mapping)
                      and str(effect.get("type", "")).lower() == property_name.split(".")[0]
                      and (not wanted or _effect_identity(effect) == wanted)]
        if len(candidates) != 1:
            raise VmeFfmpegCompileError("effect keyframes must identify exactly one matching effect")
        claim = (candidates[0], property_name)
        if claim in claimed:
            raise VmeFfmpegCompileError("duplicate keyframe curves for the same effect")
        claimed.add(claim)
        limits = bridge_anim.keyframe_target_defaults(property_name)
        assert limits is not None
        points = group.get("points")
        if not isinstance(points, list) or not 1 <= len(points) <= bridge_anim.MAX_KEYFRAME_POINTS:
            raise VmeFfmpegCompileError("effect keyframes require 1 to 64 numeric points")
        times: set[float] = set()
        for point in points:
            if not isinstance(point, Mapping):
                raise VmeFfmpegCompileError("effect keyframe points must be objects")
            when = round(_number(point.get("time"), "effect keyframe time", 0, duration), 3)
            _number(point.get("value"), "effect keyframe value", float(limits["min"]), float(limits["max"]))
            if when in times:
                raise VmeFfmpegCompileError("effect keyframe times must be distinct to the millisecond")
            times.add(when)
            if point.get("ease", "linear") not in bridge_anim.KEYFRAME_EASINGS:
                raise VmeFfmpegCompileError("effect keyframe easing is unsupported")


def _effect_parameter_curve(
    clip: Mapping[str, Any], effect: Mapping[str, Any], parameter: str,
    default: float, *, time_var: str = "t",
) -> str | None:
    property_name = str(effect.get("type", "")).lower() + "." + parameter
    group = _animated_effect_group(clip, effect, property_name)
    if group is None:
        return None
    return bridge_anim.ffmpeg_keyframe_expr(
        property_name, group["points"], default_value=default,
        duration=_clip_duration(clip), time_var=time_var,
    )


def _effect_curve(
    clip: Mapping[str, Any], effect: Mapping[str, Any], strength: float,
) -> tuple[str | None, float]:
    group = _animated_effect_group(clip, effect)
    if group is None:
        return None, strength
    points = group["points"]
    return bridge_anim.ffmpeg_keyframe_expr(
        str(group["property"]).lower(), points, default_value=strength,
        duration=_clip_duration(clip),
    ), max(strength, *(float(point["value"]) for point in points))


def _curve(
    clip: Mapping[str, Any],
    property_name: str,
    default: float,
    duration: float,
    *,
    time_offset: float = 0.0,
    beat_projection: ManualBeatClipProjection | None = None,
    timeline_time: bool = False,
) -> tuple[str, bool]:
    points = _keyframe_points(clip, property_name)
    if points:
        expression = bridge_anim.ffmpeg_keyframe_expr(
            property_name,
            points,
            default_value=default,
            duration=duration,
            time_var="t",
            time_offset=time_offset,
        )
        dynamic = True
    else:
        expression = _fmt(default)
        dynamic = False
    if beat_projection is not None:
        try:
            expression, beat_dynamic = beat_projection.combine(
                property_name,
                expression,
                timeline_time=timeline_time,
            )
        except ManualBeatReactorError as exc:
            raise VmeFfmpegCompileError(str(exc)) from exc
        dynamic = dynamic or beat_dynamic
    return expression, dynamic


def _validate_features(project: Mapping[str, Any], clips: list[dict[str, Any]]) -> None:
    output = project["output"]
    for key in (
        "_beat_sources",
        "_background_beat_reactors",
        "beat_sources",
        "beat_reactors",
    ):
        if key in output:
            raise VmeFfmpegCompileError(
                f"output.{key} is donor render context and is not a qualified project input"
            )
    unsupported_effects: set[str] = set()
    unsupported_keyframes: set[str] = set()
    for clip in clips:
        effects = [
            *(clip.get("track_effects") or []),
            *(clip.get("effects") or []),
        ]
        for effect_index, effect in enumerate(effects):
            if not isinstance(effect, Mapping):
                raise VmeFfmpegCompileError("clip effects must be objects")
            if effect.get("enabled", True) is False:
                continue
            effect_type = str(effect.get("type", "") or "").lower()
            if effect_type not in _SUPPORTED_EFFECTS:
                unsupported_effects.add(effect_type or "<missing>")
            elif effect_type not in {"none", "key_color"}:
                if str(clip.get("type", "video") or "video").lower() not in {"image", "video"}:
                    raise VmeFfmpegCompileError(f"{effect_type} requires a visual clip")
            elif effect_type == "key_color":
                unexpected = sorted(set(effect) - _KEY_COLOR_FIELDS)
                if unexpected:
                    raise VmeFfmpegCompileError(
                        "key_color effect fields are not qualified: "
                        + ", ".join(unexpected)
                    )
                if "enabled" in effect and not isinstance(effect["enabled"], bool):
                    raise VmeFfmpegCompileError("key_color enabled must be boolean")
                if clip.get("type") not in {"video", "image"}:
                    raise VmeFfmpegCompileError(
                        "key_color is qualified only for visual clips"
                    )
                key_mode = str(effect.get("key_mode", "transparent") or "").lower()
                if key_mode not in _KEY_COLOR_MODES:
                    raise VmeFfmpegCompileError(
                        "key_color key_mode must be transparent, invert, matte, or inverse_matte"
                    )
                color = effect.get("color", "#00ff00")
                if not isinstance(color, str) or _HEX_COLOR.fullmatch(color) is None:
                    raise VmeFfmpegCompileError(
                        "key_color color must be a six-digit hex color"
                    )
                for field in ("similarity", "blend"):
                    if field in effect:
                        value = effect[field]
                        if (
                            isinstance(value, bool)
                            or not isinstance(value, (int, float))
                            or not math.isfinite(float(value))
                        ):
                            raise VmeFfmpegCompileError(
                                f"key_color {field} must be finite numeric"
                            )
                if "spill_suppression" in effect:
                    spill = effect["spill_suppression"]
                    if (
                        isinstance(spill, bool)
                        or not isinstance(spill, (int, float))
                        or not math.isfinite(float(spill))
                    ):
                        raise VmeFfmpegCompileError(
                            "key_color spill_suppression must be finite numeric"
                        )
                if "strength" in effect:
                    strength = effect["strength"]
                    if (
                        isinstance(strength, bool)
                        or not isinstance(strength, (int, float))
                        or not math.isfinite(float(strength))
                        or float(strength) != 1.0
                    ):
                        raise VmeFfmpegCompileError(
                            "key_color strength must be the canonical value 1"
                        )
                if any(
                    not isinstance(group, Mapping)
                    or str(group.get("property", "")).lower() not in _KEY_COLOR_CLIP_ANIMATION
                    for group in clip.get("keyframes") or []
                ):
                    raise VmeFfmpegCompileError(
                        "key_color supports only opacity, position and color-grade keyframes"
                    )
                if any(
                    isinstance(later, Mapping)
                    and later.get("enabled", True) is not False
                    for later in effects[effect_index + 1 :]
                ):
                    raise VmeFfmpegCompileError(
                        "key_color must be the final enabled clip effect"
                    )
        for group in clip.get("keyframes") or []:
            if not isinstance(group, Mapping):
                raise VmeFfmpegCompileError("clip keyframes must be objects")
            property_name = str(group.get("property", "") or "").lower()
            if property_name == "text.rotation" and clip.get("type") != "text":
                raise VmeFfmpegCompileError("text.rotation requires a text clip")
            if property_name not in _SUPPORTED_KEYFRAMES:
                unsupported_keyframes.add(property_name or "<missing>")
        _validate_animated_effect_groups(clip)
    if unsupported_effects:
        raise VmeFfmpegCompileError(
            "unsupported effect types: " + ", ".join(sorted(unsupported_effects))
        )
    if unsupported_keyframes:
        raise VmeFfmpegCompileError(
            "unsupported keyframe properties: "
            + ", ".join(sorted(unsupported_keyframes))
        )


def _validate_key_color_composition(
    clips: list[dict[str, Any]],
    *,
    beat_projections: tuple[ManualBeatClipProjection, ...],
) -> None:
    for index, clip in enumerate(clips):
        effects = [*(clip.get("track_effects") or []), *(clip.get("effects") or [])]
        if not any(
            effect.get("enabled", True) is not False
            and str(effect.get("type", "") or "").lower() == "key_color"
            for effect in effects
        ):
            continue
        if any(
            item.property_name not in _KEY_COLOR_BEAT_TARGETS
            for item in beat_projections[index].expressions
        ):
            raise VmeFfmpegCompileError(
                "key_color supports only opacity and position beat targets"
            )


def _endpoint(
    clip: Mapping[str, Any],
    key: str,
    timeline: Mapping[str, Any],
    *,
    global_endpoint: bool,
    duration: float,
) -> tuple[str, float]:
    value = clip.get(key)
    if not isinstance(value, Mapping) and global_endpoint:
        value = timeline.get(key)
    if not isinstance(value, Mapping):
        return "cut", 0.0
    transition_type = str(value.get("type", "cut") or "cut").lower()
    if transition_type not in {"cut", "fade", "fadeblack", "fadewhite"}:
        raise VmeFfmpegCompileError(f"unsupported {key} endpoint type")
    if transition_type == "cut":
        return "cut", 0.0
    endpoint_duration = _bounded(value.get("duration", 0.5), 0.5, 0.04, 5.0)
    return transition_type, min(endpoint_duration, duration)


def _beat_geq_time(expression: str) -> str:
    """Use GEQ's frame-time symbol for an already validated beat expression."""

    return re.sub(r"(?<![A-Za-z_])t(?![A-Za-z_])", "T", expression)


def _keyed_color_fade(
    *, color: str, direction: str, fade_duration: float, clip_duration: float,
) -> str:
    # FFmpeg's fade filter can turn a keyed black subject transparent even
    # with alpha=0. Change RGB explicitly and carry the existing key mask.
    progress = (
        f"min(1,max(0,T/{fade_duration:.6f}))"
        if direction == "in"
        else f"min(1,max(0,({clip_duration:.6f}-T)/{fade_duration:.6f}))"
    )
    channels = (
        [f"{channel}='{channel}(X,Y)*({progress})'" for channel in "rgb"]
        if color == "black"
        else [f"{channel}='255-(255-{channel}(X,Y))*({progress})'" for channel in "rgb"]
    )
    return "format=rgba,geq=" + ":".join([*channels, "a='alpha(X,Y)'"])


def _beat_geq_sample(x: str, y: str) -> str:
    x, y = f"clip({x}\\,0\\,W-1)", f"clip({y}\\,0\\,H-1)"
    return "format=gbrap,geq=" + ":".join(
        [f"{channel}='{channel}({x}\\,{y})'" for channel in "rgb"]
        + [f"a='alpha({x}\\,{y})'"]
    )


def _manual_beat_effect_filter(
    property_name: str, value_expression: str, *, enable_expression: str | None = None,
    maximum: float = 2.0,
) -> str:
    """Translate one compiler-owned manual-grid value into fixed FFmpeg grammar."""

    enable_expression = enable_expression or value_expression
    gate = f":enable='gt({enable_expression}\\,0.025)'"
    # These donor targets use the target's maximum as the fixed effect amount;
    # the raw beat envelope gates each binding independently in reactor order.
    if property_name == "blur.strength":
        radius = int(round(5.0 * maximum))
        return f"boxblur={radius}:1{gate}" if radius > 0 else "null"
    if property_name == "grain.strength":
        amount = int(round(10.0 * maximum))
        return f"noise=alls={amount}:allf=t+u{gate}" if amount > 0 else "null"
    if property_name == "scanlines.line_opacity":
        return (f"drawgrid=x=0:y=0:width=iw:height=4:thickness=1:"
                f"color=black@{maximum:.3f}{gate}") if maximum > 0 else "null"
    if property_name == "pixelate.strength":
        size = 1 + int(round(15.0 * maximum))
        return f"pixelize=w={size}:h={size}:m=avg{gate}" if maximum > 0.001 and size > 1 else "null"
    if property_name == "glow.strength":
        if maximum <= 0.001:
            return "null"
        filters = []
        if 10.0 * maximum > 0.05:
            filters.append(f"gblur=sigma={4.5 * maximum:.3f}:steps=2{gate}")
        if 0.65 * min(1.0, maximum) > 0.001:
            intensity = f"((0.65)*(min(1\\,({value_expression}))))"
            filters.append(f"eq=brightness='min(0.45\\,0.16*({intensity}))':"
                           f"contrast='1+0.18*({intensity})':"
                           f"saturation='1+0.12*({intensity})':eval=frame")
        return ",".join(filters) or "null"
    if property_name == "brightness_contrast.strength":
        return (
            "eq="
            f"brightness='0.18*(({value_expression})-1)':"
            f"contrast='max(0.1\\,1+0.45*(({value_expression})-1))':eval=frame"
        )
    if property_name == "exposure.strength":
        return f"eq=brightness='0.28*(({value_expression})-1)':eval=frame"
    if property_name == "highlight_pop.strength":
        # Multiplicative gamma/contrast/saturation lift: bright highlights & neon
        # accents bloom smoothly on the beat while dark backgrounds stay deep black.
        return (
            "eq="
            f"gamma='1+0.28*({value_expression})':"
            f"contrast='1+0.12*({value_expression})':"
            f"saturation='1+0.24*({value_expression})':eval=frame"
        )
    if property_name == "saturate.strength":
        return f"eq=saturation='1+({value_expression})':eval=frame"
    if property_name == "hue_shift.strength":
        return f"hue=h='180.0*(({value_expression})-1)'"
    if property_name == "light_flash.strength":
        return (
            "eq=brightness="
            f"'if(gt({enable_expression}\\,0.025)\\,0.450*({value_expression})\\,0)':"
            "eval=frame"
        )
    if property_name == "rgb_jitter.strength":
        # Exact club_strobe target: donor max1.7 -> round(12*1.7)=20px,
        # vertical shift20//3=6px. The burst and raw beat envelope both gate it.
        return (
            "format=rgba,rgbashift=rh=20:rv=6:bh=-20:bv=-6:edge=smear:"
            f"enable='(lt(mod(t*12.000\\,1)\\,0.350))*(gt({enable_expression}\\,0.025))'"
        )
    if property_name == "glitch.strength":
        if maximum <= 0.001:
            return "null"
        burst = max(0.02, min(0.95, 0.45 * maximum))
        chroma = int(round(12 * maximum))
        block = max(1, int(round(18 * maximum)))
        dropout = 0.25 * min(1.0, maximum)
        pulse = f"lt(mod(t*9.000\\,1)\\,{burst:.3f})"
        pulse_gate = f":enable='({pulse})*(gt({enable_expression}\\,0.025))'"
        filters = [
            f"format=rgba,rgbashift=rh={chroma}:bh={-chroma}:edge=wrap{pulse_gate}"
        ] if chroma else []
        x = "(mod(T*334.530\\,W)-W/2)"
        y = "mod(T*874.170\\,H)"
        mask = (f"gte(X\\,{x})*lt(X\\,{x}+W)*"
                f"gte(Y\\,{y})*lt(Y\\,{y}+{block})*"
                f"lt(mod(T*9.000\\,1)\\,{burst:.3f})")
        blend = f"({0.20 + dropout * 0.55:.3f}*{mask})"
        filters.append("format=gbrap,geq=" + ":".join(
            [f"{c}='{c}(X,Y)+(255-{c}(X,Y))*{blend}'" for c in "rgb"]
            + ["a='alpha(X,Y)'"]
        ) + gate)
        if dropout > 0.001:
            noise = int(round(dropout * 24))
            filters.append(
                f"noise=c0s={noise}:c1s={noise}:c2s={noise}:c3s=0:all_seed=0:allf=t+u{pulse_gate}"
            )
        return ",".join(filters)
    if property_name == "vhs_damage.strength":
        if maximum <= 0.001:
            return "null"
        strength = min(1.0, maximum)
        noise = int(round(12 * strength))
        opacity = 0.18 * strength
        smear = int(round(10 * maximum))
        bars = 0.25 * strength
        wobble = 0.35 * maximum
        filters = []
        if noise:
            filters.append(
                f"format=gbrap,noise=c0s={noise}:c1s={noise}:c2s={noise}:c3s=0:allf=t+u{gate}"
            )
        if opacity > 0.001:
            row = "(Y-T*12.000)"
            gain = f"(1-{opacity:.3f}*lt({row}-4*floor({row}/4)\\,1))"
            filters.append("format=gbrap,geq=" + ":".join(
                [f"{c}='{c}(X,Y)*{gain}'" for c in "rgb"]
                + ["a='alpha(X,Y)'"]
            ) + gate)
        if smear:
            filters.append(
                f"format=rgba,rgbashift=rh={smear}:bh={-max(1, smear // 2)}:edge=smear{gate}"
            )
        if bars > 0.001:
            y = f"mod(T*{18.0 + wobble * 35.0:.3f}\\,H)"
            height = max(2, int(round(4 + 16 * bars)))
            blend = f"({0.10 + bars * 0.35:.3f}*gte(Y\\,{y})*lt(Y\\,{y}+{height}))"
            filters.append("format=gbrap,geq=" + ":".join(
                [f"{c}='{c}(X,Y)+(255-{c}(X,Y))*{blend}'" for c in "rgb"]
                + ["a='alpha(X,Y)'"]
            ) + gate)
        filters.append(
            f"eq=saturation={max(0.1, 1.0 - 0.18 * maximum):.3f}:"
            f"contrast={1.0 + 0.08 * maximum:.3f}{gate}"
        )
        return ",".join(filters)
    if property_name in {
        "camera_shake.strength", "camera_shake.amount",
        "camera_push_in.strength", "camera_push_in.amount", "camera_push_out.strength",
    }:
        value = _beat_geq_time(value_expression)
        if property_name.startswith("camera_shake."):
            # A zero beat is an identity sample, without the donor's permanent
            # 1.12x crop on otherwise idle footage.
            zoom = f"(1+0.12*gt({value}\\,0.025))"
            factor = 8 if property_name.endswith(".strength") else 1
            amplitude = f"min(min(W\\,H)*0.055\\,max(0\\,({value})*{factor}))"
            x = f"X/{zoom}+(W-W/{zoom})/2+sin(T*50.264)*({amplitude})/{zoom}"
            y = f"Y/{zoom}+(H-H/{zoom})/2+cos(T*40.968)*({amplitude})/{zoom}"
        else:
            if property_name == "camera_push_in.amount":
                amount = f"min(0.50\\,max(0\\,{value}))"
            elif property_name == "camera_push_out.strength":
                amount = f"min(0.24\\,max(0\\,({maximum:.6f}-({value}))*0.12))"
            else:
                amount = f"min(0.24\\,max(0\\,({value})*0.12))"
            zoom = f"(1+{amount})"
            x = f"X/{zoom}+(W-W/{zoom})/2"
            y = f"Y/{zoom}+(H-H/{zoom})/2"
        return _beat_geq_sample(x, y)
    if property_name in {"chromatic_aberration.strength", "chromatic_aberration.offset"}:
        value = _beat_geq_time(value_expression)
        offset = f"min(64\\,max(0\\,({value})*8))" if property_name.endswith(".strength") else f"min(64\\,max(0\\,{value}))"
        red_x = f"clip(X+({offset})\\,0\\,W-1)"
        blue_x = f"clip(X-({offset})\\,0\\,W-1)"
        return (
            "format=rgba,"
            f"geq=r='r({red_x}\\,Y)':g='g(X\\,Y)':"
            f"b='b({blue_x}\\,Y)':a='alpha(X\\,Y)'"
        )
    if property_name == "zoom_blur.strength":
        value = _beat_geq_time(value_expression)
        amount = f"min(0.50\\,max(0\\,({value})*0.14))"
        zoom = f"(1+{amount})"
        x = f"X/{zoom}+(W-W/{zoom})/2"
        y = f"Y/{zoom}+(H-H/{zoom})/2"
        return (
            _beat_geq_sample(x, y)
            + f",gblur=sigma=2.800:steps=2:planes=7{gate}"
        )
    if property_name == "echo_trails.strength":
        if controls := _echo_trail_controls({"strength": maximum}):
            frames, decay, mix, _mode = controls
            weights = " ".join(
                f"{weight:.3f}" for weight in
                [1.0, *(max(0.02, decay ** n * mix) for n in range(1, frames))]
            )
            return f"format=gbrap,tmix=frames={frames}:weights='{weights}':scale=0{gate}"
        return "null"
    if property_name == "strobe.strength":
        return f"eq=brightness='min(0.95\\,0.65*({value_expression}))':eval=frame"
    if property_name in {"vignette.radius", "vignette.strength"}:
        return (
            f"vignette=angle='max(0.35\\,1.05-({value_expression})*0.250)':"
            "eval=frame:mode=forward:"
            f"enable='gt({enable_expression}\\,0.025)':x0=w*0.500:y0=h*0.500"
        )
    raise VmeFfmpegCompileError(
        f"manual beat effect target {property_name!r} is not qualified"
    )


def _manual_beat_effect_filters(
    beat_projection: ManualBeatClipProjection,
) -> list[str]:
    """Retain independently gated donor effects; combine the scalar targets."""
    filters: list[str] = []
    combined: set[str] = set()
    for expression in beat_projection.expressions:
        property_name = expression.property_name
        if property_name not in MANUAL_BEAT_EFFECT_TARGETS:
            continue
        if property_name in MANUAL_BEAT_ORDERED_EFFECT_TARGETS:
            filters.append(_manual_beat_effect_filter(
                property_name, expression.local_value_expression,
                enable_expression=expression.local_enable_expression,
                maximum=expression.maximum,
            ))
            continue
        if property_name in combined:
            continue
        combined.add(property_name)
        neutral = (
            "0"
            if property_name
            in {
                "saturate.strength",
                "strobe.strength",
                "light_flash.strength",
                "rgb_jitter.strength",
                "vignette.radius",
                "vignette.strength",
            }
            else "1"
        )
        try:
            value_expression, dynamic = beat_projection.combine(
                property_name,
                neutral,
                timeline_time=False,
            )
        except ManualBeatReactorError as exc:
            raise VmeFfmpegCompileError(str(exc)) from exc
        if dynamic:
            enable_expression = next((item.local_enable_expression for item in beat_projection.expressions
                                      if item.property_name == property_name and item.local_enable_expression is not None), None)
            filters.append(_manual_beat_effect_filter(property_name, value_expression,
                                                     enable_expression=enable_expression))
    return filters


def _hex_hsl(
    value: Any,
    fallback: str = "#ffffff",
) -> tuple[float, float, float]:
    default = (
        fallback
        if isinstance(fallback, str) and _HEX_COLOR.fullmatch(fallback)
        else "#ffffff"
    )
    color = value if isinstance(value, str) and _HEX_COLOR.fullmatch(value) else default
    raw = color[1:]
    red, green, blue = (
        int(raw[offset : offset + 2], 16) / 255.0 for offset in (0, 2, 4)
    )
    high = max(red, green, blue)
    low = min(red, green, blue)
    lightness = (high + low) / 2.0
    if abs(high - low) < 1e-9:
        return 0.0, 0.0, lightness
    delta = high - low
    saturation = (
        delta / (2.0 - high - low)
        if lightness > 0.5
        else delta / (high + low)
    )
    if high == red:
        hue = ((green - blue) / delta + (6 if green < blue else 0)) / 6.0
    elif high == green:
        hue = ((blue - red) / delta + 2) / 6.0
    else:
        hue = ((red - green) / delta + 4) / 6.0
    return (
        hue * 360.0,
        max(0.0, min(1.0, saturation)),
        max(0.0, min(1.0, lightness)),
    )


def _mirror_geq_filter(mode: str, split_center: float) -> str:
    center = max(0.0, min(1.0, split_center))
    x_expression = "X"
    y_expression = "Y"
    if mode in {"horizontal", "quadrant"}:
        x_expression = (
            f"clip(if(lte(X\\,W*{center:.3f})\\,X\\,"
            f"2*W*{center:.3f}-X)\\,0\\,W-1)"
        )
    if mode in {"vertical", "quadrant"}:
        y_expression = (
            f"clip(if(lte(Y\\,H*{center:.3f})\\,Y\\,"
            f"2*H*{center:.3f}-Y)\\,0\\,H-1)"
        )
    return (
        "format=rgba,"
        f"geq=r='r({x_expression}\\,{y_expression})':"
        f"g='g({x_expression}\\,{y_expression})':"
        f"b='b({x_expression}\\,{y_expression})':"
        f"a='alpha({x_expression}\\,{y_expression})'"
    )


def _animated_chromatic_filter(
    offset: str, angle: str, strength: str, red_scale: float,
    blue_scale: float, *, wrap: bool, jitter: float, jitter_rate: float,
) -> str:
    """Sample animated color shifts per frame; static shifts use rgbashift."""

    amount = f"min(64\\,max(0\\,({offset})*({strength})))"
    if jitter > 0.001:
        gate = f"lt(mod(T*{jitter_rate:.3f}\\,1)\\,{max(0.02, jitter):.3f})"
        amount = f"({amount})*({gate})"
    radians = f"(({angle})*0.017453293)"

    def coordinate(axis: str, delta: str, dimension: str) -> str:
        shifted = f"{axis}+({delta})"
        return (f"mod(mod({shifted}\\,{dimension})+{dimension}\\,{dimension})"
                if wrap else f"clip({shifted}\\,0\\,{dimension}-1)")

    red_dx = f"({amount})*{red_scale:.6f}*cos({radians})"
    red_dy = f"({amount})*{red_scale:.6f}*sin({radians})"
    blue_dx = f"-({amount})*{blue_scale:.6f}*cos({radians})"
    blue_dy = f"-({amount})*{blue_scale:.6f}*sin({radians})"
    red_x = coordinate("X", red_dx, "W")
    red_y = coordinate("Y", red_dy, "H")
    blue_x = coordinate("X", blue_dx, "W")
    blue_y = coordinate("Y", blue_dy, "H")
    return (
        "format=rgba,"
        f"geq=r='r({red_x}\\,{red_y})':g='g(X\\,Y)':"
        f"b='b({blue_x}\\,{blue_y})':a='alpha(X\\,Y)'"
    )


def _echo_trail_controls(effect: Mapping[str, Any]) -> tuple[int, float, float, str] | None:
    strength = _bounded(effect.get("strength", 1.0), 1.0, 0.0, 2.0)
    mix = _bounded(effect.get("mix", 0.75), 0.75, 0.0, 1.0) * min(1.0, strength)
    if effect.get("enabled", True) is False or strength <= 0.001 or mix <= 0.001:
        return None
    frames = int(round(_bounded(effect.get("frames", 5.0), 5.0, 2.0, 12.0)))
    decay = _bounded(effect.get("decay", 0.65), 0.65, 0.0, 1.0)
    mode = str(effect.get("trail_mode", "mix") or "mix").lower()
    return frames, decay, mix, mode if mode in {"mix", "ghost", "darken"} else "mix"


def _motion_smear_frames(effect: Mapping[str, Any]) -> int:
    if effect.get("enabled", True) is False:
        return 0
    smear = _bounded(effect.get("smear", 0.0), 0.0, 0.0, 1.0)
    return max(2, min(5, 2 + int(round(smear * 3)))) if smear > 0.001 else 0


def vme_temporal_buffer_bytes(
    project: Mapping[str, Any], *, beat_echo_instances: int = 0,
    probes: Mapping[str, VmeMediaProbe] | None = None,
) -> int:
    """Reserve retained frames for echo and camera-smear chains in a validated render.

    Separate FFmpeg filter instances may retain their buffers until teardown,
    so sequential clips cannot safely share one reservation. The echo chain pins
    four 8-bit planes; normal decoder/encoder memory remains separate.
    """
    if not isinstance(beat_echo_instances, int) or not 0 <= beat_echo_instances <= MAX_MANUAL_BEAT_BINDINGS:
        raise VmeFfmpegCompileError("beat echo instance count exceeds its bound")
    frames = beat_echo_instances * 7  # Five tmix frames plus two filter-stage frames.
    for clip in project.get("timeline", {}).get("clips", []):
        if clip.get("type") in {"audio", "text"}:
            continue
        for effect in [*(clip.get("track_effects") or []), *(clip.get("effects") or [])]:
            if str(effect.get("type", "")).lower() == "echo_trails":
                _, peak = _effect_curve(
                    clip, effect, _bounded(effect.get("strength", 1.0), 1.0, 0.0, 2.0)
                )
                if controls := _echo_trail_controls({**effect, "strength": peak}):
                    frames += controls[0] + (4 if controls[3] == "ghost" else 3 if controls[3] == "darken" else 2)
            elif str(effect.get("type", "")).lower() in _CAMERA_EFFECTS:
                if smear_frames := _motion_smear_frames(effect):
                    frames += smear_frames + 2
    interpolation_bytes = 0
    output = project.get("output") or {}
    if str(output.get("fps_interpolation", "")).lower() == "minterpolate":
        # Interpolation runs before scaling. Budget source dimensions, including
        # a separate transition-preroll instance, rather than just output pixels.
        # 32 RGBA-equivalent frames conservatively cover retained images and
        # motion-search working data per instance. Existing broker limits apply.
        for clip in project.get("timeline", {}).get("clips", []):
            if clip.get("type") != "video":
                continue
            probe = (probes or {}).get(clip.get("media_id"))
            if probe is None or not probe.fps:
                raise VmeFfmpegCompileError("Frame interpolation requires verified video frame rates")
            if float(output["fps"]) > probe.fps + 0.5:
                interpolation_bytes += 2 * 32 * (((probe.width + 63) // 64) * 64) * probe.height * 4
    if not frames:
        return interpolation_bytes
    width = _integer(output.get("width"), "output width", 16, 16_384)
    height = _integer(output.get("height"), "output height", 16, 16_384)
    # Include padded plane strides as well as the visible pixels.
    aligned_width = ((width + 63) // 64) * 64
    return frames * aligned_width * height * 4 + interpolation_bytes


def _effect_filters(
    clip: Mapping[str, Any],
    beat_projection: ManualBeatClipProjection | None = None,
) -> list[str]:
    filters: list[str] = []
    for effect in [*(clip.get("track_effects") or []), *(clip.get("effects") or [])]:
        if effect.get("enabled", True) is False:
            continue
        effect_type = str(effect.get("type", "") or "").lower()
        strength = _bounded(effect.get("strength", 1.0), 1.0, 0.0, 2.0)
        strength_expression, strength = _effect_curve(clip, effect, strength)
        strength_gate = (f":enable='gt({strength_expression}\\,0.025)'"
                         if strength_expression is not None else "")
        if effect_type in _CAMERA_EFFECTS or effect_type == "zoom_blur":
            if effect_type == "zoom_blur" and strength <= 0.001:
                continue
            center_x = _bounded(effect.get("center_x", 0.5), 0.5, 0.0, 1.0)
            center_y = _bounded(effect.get("center_y", 0.5), 0.5, 0.0, 1.0)
            if effect_type == "camera_shake":
                rate = _bounded(effect.get("rate", 8.0), 8.0, 0.5, 30.0)
                amplitude_base = _bounded(effect.get("amplitude", 8.0), 8.0, 0.0, 32.0)
                if strength_expression is not None:
                    value = _beat_geq_time(strength_expression)
                    zoom = f"(1+0.12*gt({value}\\,0.025))"
                    amplitude_expr = (f"min(min(W\\,H)*0.055\\,"
                                      f"max(0\\,({value})*{amplitude_base:.3f}))/{zoom}")
                else:
                    zoom = "1.12"
                    amplitude_expr = f"min(min(W\\,H)*0.055\\,{amplitude_base * strength:.3f})/{zoom}"
                x = f"X/{zoom}+(W-W/{zoom})/2+sin(T*{rate * 6.283:.3f})*{amplitude_expr}"
                y = f"Y/{zoom}+(H-H/{zoom})/2+cos(T*{rate * 5.121:.3f})*{amplitude_expr}"
            else:
                if effect_type == "zoom_blur":
                    zoom_base = _bounded(effect.get("zoom", 0.14), 0.14, 0.0, 0.5)
                    zoom_curve = _effect_parameter_curve(clip, effect, "zoom", zoom_base, time_var="T")
                    if strength_expression is not None:
                        amount = (f"({zoom_curve or _fmt(zoom_base)})*"
                                  f"({_beat_geq_time(strength_expression)})")
                    else:
                        amount = f"({zoom_curve})*{strength:.6f}" if zoom_curve is not None else f"{zoom_base * strength:.5f}"
                    pulse = _bounded(effect.get("pulse", 0.0), 0.0, 0.0, 1.0) * strength
                    rate = _bounded(effect.get("pulse_rate", 4.0), 4.0, 0.5, 30.0)
                    zoom = f"(1+{amount}+{0.08 * pulse:.5f}*(0.5+0.5*sin(T*{2 * math.pi * rate:.6f})))"
                    progress = "0"
                else:
                    duration = max(0.1, _clip_duration(clip))
                    progress = f"(min(T\\,{duration:.6f})/{duration:.6f})"
                    easing = str(effect.get("easing", "linear") or "linear").lower()
                    if easing == "ease_in":
                        progress = f"pow({progress}\\,2)"
                    elif easing == "ease_out":
                        progress = f"(1-pow(1-{progress}\\,2))"
                    elif easing == "ease_in_out":
                        progress = f"if(lte({progress}\\,0.5)\\,2*pow({progress}\\,2)\\,1-2*pow(1-{progress}\\,2))"
                    amount = _bounded(effect.get("zoom", 0.04 + strength * 0.10), 0.04 + strength * 0.10, 0.0, 0.5)
                    zoom = (f"(1+{amount:.5f}*{progress})" if effect_type == "camera_push_in" else
                            f"(1+{amount:.5f}-{amount:.5f}*{progress})" if effect_type == "camera_push_out" else
                            f"(1+{amount:.5f})")
                    if strength_expression is not None and effect_type in {"camera_push_in", "camera_push_out"}:
                        value = _beat_geq_time(strength_expression)
                        if effect_type == "camera_push_out":
                            value = f"max(0\\,1-({value}))"
                        zoom = f"(1+min(0.24\\,max(0\\,({value})*0.12)))"
                x_fraction = f"(1-{progress})" if effect_type == "camera_pan_left" else progress if effect_type == "camera_pan_right" else f"{center_x:.3f}"
                y_fraction = f"(1-{progress})" if effect_type == "camera_pan_up" else progress if effect_type == "camera_pan_down" else f"{center_y:.3f}"
                x = f"X/{zoom}+(W-W/{zoom})*{x_fraction}"
                y = f"Y/{zoom}+(H-H/{zoom})*{y_fraction}"
            # One frame in, one frame out. Sample alpha with the image rather
            # than letting zoompan negotiate an opaque pixel format.
            x, y = f"clip({x}\\,0\\,W-1)", f"clip({y}\\,0\\,H-1)"
            filters.append("format=gbrap,geq=" + ":".join(
                [f"{c}='{c}({x}\\,{y})'" for c in "rgb"] + [f"a='alpha({x}\\,{y})'"]
            ))
            if effect_type == "zoom_blur":
                radius = _bounded(effect.get("radius", 8.0), 8.0, 0.0, 32.0) * strength
                if radius > 0.05:
                    enabled = (f":enable='gt({strength_expression}\\,0.025)'"
                               if strength_expression is not None else "")
                    filters.append(f"gblur=sigma={radius * 0.35:.3f}:steps=2:planes=7{enabled}")
            elif smear_frames := _motion_smear_frames(effect):
                filters.append(f"format=gbrap,tmix=frames={smear_frames}:weights='{' '.join(['1'] * smear_frames)}':scale=0")
        elif effect_type == "cinematic":
            contrast = (
                _bounded(effect.get("contrast"), 1.16, 0.1, 3.0)
                if "contrast" in effect
                else _bounded(1.0 + 0.16 * strength, 1.16, 0.1, 3.0)
            )
            saturation = (
                _bounded(effect.get("saturation"), 0.86, 0.0, 4.0)
                if "saturation" in effect
                else _bounded(1.0 - 0.14 * strength, 0.86, 0.0, 4.0)
            )
            brightness = (
                _bounded(effect.get("brightness"), -0.025, -0.3, 0.3)
                if "brightness" in effect
                else _bounded(-0.025 * strength, -0.025, -0.3, 0.3)
            )
            filters.append(
                f"eq=contrast={contrast:.3f}:saturation={saturation:.3f}:"
                f"brightness={brightness:.3f}"
            )
        elif effect_type in {"film_warm", "film_cool"}:
            warm = effect_type == "film_warm"
            contrast = (
                _bounded(effect.get("contrast"), 1.08, 0.1, 3.0)
                if "contrast" in effect
                else _bounded(1.0 + 0.08 * strength, 1.08, 0.1, 3.0)
            )
            saturation_default = 0.96 if warm else 0.95
            saturation_scale = 0.04 if warm else 0.05
            saturation = (
                _bounded(effect.get("saturation"), saturation_default, 0.0, 4.0)
                if "saturation" in effect
                else _bounded(
                    1.0 - saturation_scale * strength,
                    saturation_default,
                    0.0,
                    4.0,
                )
            )
            temperature_default = 0.6 if warm else -0.6
            temperature = _bounded(
                effect.get("temperature_shift", temperature_default),
                temperature_default,
                -1.0,
                1.0,
            )
            red_scale, blue_scale = ((0.10, -0.07) if warm else (0.07, -0.10))
            filters.append(
                f"eq=contrast={contrast:.3f}:saturation={saturation:.3f},"
                f"colorbalance=rs={red_scale * temperature:.3f}:"
                f"bs={blue_scale * temperature:.3f}"
            )
        elif effect_type == "matte":
            contrast = (
                _bounded(effect.get("contrast"), 0.9, 0.1, 3.0)
                if "contrast" in effect
                else _bounded(1.0 - 0.10 * strength, 0.9, 0.1, 3.0)
            )
            saturation = (
                _bounded(effect.get("saturation"), 0.92, 0.0, 4.0)
                if "saturation" in effect
                else _bounded(1.0 - 0.08 * strength, 0.92, 0.0, 4.0)
            )
            brightness = (
                _bounded(effect.get("brightness"), 0.04, -0.3, 0.3)
                if "brightness" in effect
                else _bounded(0.04 * strength, 0.04, -0.3, 0.3)
            )
            filters.append(
                f"eq=contrast={contrast:.3f}:saturation={saturation:.3f}:"
                f"brightness={brightness:.3f}"
            )
        elif effect_type == "strobe":
            rate = _bounded(effect.get("rate", 6.0), 6.0, 0.5, 30.0)
            rate_curve = _effect_parameter_curve(clip, effect, "rate", rate)
            rate_term = f"({rate_curve})" if rate_curve is not None else f"{rate:.3f}"
            duty = _bounded(effect.get("duty", 0.18), 0.18, 0.02, 0.80)
            phase = _bounded(effect.get("phase", 0.0), 0.0, 0.0, 1.0)
            mode = str(effect.get("flash_mode", "white") or "white").lower()
            if mode not in {"white", "black", "color", "invert"}:
                mode = "white"
            default_high = min(0.95, strength * 0.65) * (-1 if mode == "black" else 1)
            high = _bounded(effect.get("high_brightness", default_high), default_high, -0.95, 0.95)
            low = _bounded(effect.get("low_brightness", 0.0), 0.0, -0.95, 0.95)
            flicker = _bounded(effect.get("flicker", 0.0), 0.0, 0.0, 1.0)
            flash = f"lt(mod(t*{rate_term}+{phase:.3f}\\,1)\\,{duty:.3f})"
            if strength_expression is not None and mode in {"color", "invert"}:
                flash = f"({flash})*gt({strength_expression}\\,0.025)"
            active = strength > 0.001 or abs(high) > 0.001 or abs(low) > 0.001
            if mode in {"white", "black", "color"} and (abs(high) > 0.001 or abs(low) > 0.001):
                if strength_expression is not None and "high_brightness" not in effect:
                    sign = "-1" if mode == "black" else "1"
                    peak = f"{sign}*min(0.95\\,max(0\\,({strength_expression})*0.65))"
                else:
                    peak = f"{high:.3f}"
                if flicker > 0.001:
                    peak += (f"*(1-{0.35 * flicker:.3f}+{0.35 * flicker:.3f}*"
                             f"sin(t*{rate_term}*17.131))")
                # Donor eq omitted eval=frame, freezing its clock at startup.
                filters.append(f"eq=brightness='if({flash}\\,{peak}\\,{low:.3f})':eval=frame")
            if active and mode == "color":
                hue, saturation, lightness = _hex_hsl(effect.get("flash_color"), "#ffffff")
                mix = 0.35 + 0.30 * min(1.0, max(strength, abs(high), abs(low)))
                filters.append(f"colorize=hue={hue:.3f}:saturation={saturation:.3f}:"
                               f"lightness={lightness:.3f}:mix={mix:.3f}:enable='{flash}'")
            elif active and mode == "invert":
                filters.append(f"negate=enable='{flash}'")
        elif effect_type == "light_flash":
            if strength > 0.001:
                rate = _bounded(effect.get("rate", 6.0), 6.0, 0.5, 30.0)
                duty = _bounded(effect.get("duty", 0.18), 0.18, 0.02, 0.80)
                phase = _bounded(effect.get("phase", 0.0), 0.0, 0.0, 1.0)
                decay = _bounded(effect.get("decay", 0.4), 0.4, 0.0, 1.0)
                cycle = f"mod(t*{rate:.3f}+{phase:.3f}\\,1)"
                flash = f"lt({cycle}\\,{duty:.3f})"
                if strength_expression is not None:
                    flash = f"gt({strength_expression}\\,0.025)"
                falloff = f"(1-{decay:.3f}*{cycle})"
                mode = str(effect.get("flash_mode", "white") or "white").lower()
                if mode not in {"white", "black", "color", "invert"}:
                    mode = "white"
                brightness = _bounded(
                    effect.get("brightness", 0.45), 0.45, -0.8, 0.8
                ) * min(1.0, strength)
                if mode == "black":
                    brightness = -abs(brightness)
                if mode in {"white", "black", "color"} and abs(brightness) > 0.001:
                    brightness_expression = (
                        f"{brightness:.3f}*({strength_expression})"
                        if strength_expression is not None else f"{brightness:.3f}*{falloff}"
                    )
                    filters.append(
                        f"eq=brightness='if({flash}\\,{brightness_expression}\\,0)':"
                        "eval=frame"
                    )
                if mode == "color":
                    hue, saturation, lightness = _hex_hsl(
                        effect.get("flash_color"), "#ffffff"
                    )
                    color_mix = _bounded(
                        effect.get("color_mix", 0.35), 0.35, 0.0, 1.0
                    ) * min(1.0, strength)
                    if color_mix > 0.001:
                        filters.append(
                            f"colorize=hue={hue:.3f}:saturation={saturation:.3f}:"
                            f"lightness={lightness:.3f}:mix={color_mix:.3f}:"
                            f"enable='{flash}'"
                        )
                elif mode == "invert":
                    filters.append(f"negate=enable='{flash}'")
        elif effect_type == "vignette":
            center_x = _bounded(effect.get("center_x", 0.5), 0.5, 0.0, 1.0)
            center_y = _bounded(effect.get("center_y", 0.5), 0.5, 0.0, 1.0)
            intensity = _bounded(effect.get("intensity", 1.0), 1.0, 0.0, 2.0)
            mode = str(effect.get("vignette_mode", "dark") or "dark").lower()
            if mode not in {"dark", "spotlight", "light"}:
                mode = "dark"
            ffmpeg_mode = "backward" if mode == "light" else "forward"
            center = f":x0=w*{center_x:.3f}:y0=h*{center_y:.3f}"
            if strength_expression is not None:
                filters.append(
                    f"vignette=angle='max(0.35\\,1.05-({strength_expression})*{0.25 * intensity:.3f})':"
                    f"eval=frame:mode={ffmpeg_mode}:enable='gt({strength_expression}\\,0.025)'{center}"
                )
            elif strength > 0.001:
                default_angle = max(0.35, 1.05 - strength * 0.25 * intensity)
                if mode == "spotlight":
                    default_angle = max(
                        0.35,
                        default_angle - 0.12 * intensity,
                    )
                angle = (
                    _bounded(effect.get("angle"), 0.8, 0.35, 1.25)
                    if "angle" in effect
                    else default_angle
                )
                filters.append(
                    f"vignette=angle={angle:.3f}:eval=frame:mode={ffmpeg_mode}"
                    f"{center}"
                )
            color_mix = _bounded(
                effect.get("color_mix", 0.0), 0.0, 0.0, 1.0
            )
            if color_mix > 0.001:
                hue, saturation, lightness = _hex_hsl(
                    effect.get("vignette_color"),
                    "#000000",
                )
                filters.append(
                    f"colorize=hue={hue:.3f}:saturation={saturation:.3f}:"
                    f"lightness={lightness:.3f}:mix={color_mix:.3f}"
                )
        elif effect_type == "chromatic_aberration":
            offset = _bounded(effect.get("offset", 8.0), 8.0, 0.0, 48.0)
            angle = math.radians(
                _bounded(effect.get("angle", 0.0), 0.0, -180.0, 180.0)
            )
            pixels = max(0, min(64, int(round(offset * strength))))
            offset_curve = _effect_parameter_curve(clip, effect, "offset", offset, time_var="T")
            angle_curve = _effect_parameter_curve(
                clip, effect, "angle", math.degrees(angle), time_var="T"
            )
            if offset_curve is not None or angle_curve is not None or strength_expression is not None:
                red_scale = _bounded(effect.get("red_scale", 1.0), 1.0, 0.0, 2.0)
                blue_scale = _bounded(effect.get("blue_scale", 1.0), 1.0, 0.0, 2.0)
                filters.append(_animated_chromatic_filter(
                    offset_curve or _fmt(offset), angle_curve or _fmt(math.degrees(angle)),
                    _beat_geq_time(strength_expression) if strength_expression else _fmt(strength),
                    red_scale, blue_scale,
                    wrap=_bounded(effect.get("edge_wrap", 0.0), 0.0, 0.0, 1.0) >= 0.5,
                    jitter=_bounded(effect.get("jitter", 0.0), 0.0, 0.0, 1.0),
                    jitter_rate=_bounded(effect.get("jitter_rate", 12.0), 12.0, 1.0, 30.0),
                ))
            elif pixels > 0:
                red_scale = _bounded(
                    effect.get("red_scale", 1.0), 1.0, 0.0, 2.0
                )
                blue_scale = _bounded(
                    effect.get("blue_scale", 1.0), 1.0, 0.0, 2.0
                )
                red_dx = int(round(math.cos(angle) * pixels * red_scale))
                red_dy = int(round(math.sin(angle) * pixels * red_scale))
                blue_dx = int(round(-math.cos(angle) * pixels * blue_scale))
                blue_dy = int(round(-math.sin(angle) * pixels * blue_scale))
                edge = (
                    "wrap"
                    if _bounded(
                        effect.get("edge_wrap", 0.0), 0.0, 0.0, 1.0
                    )
                    >= 0.5
                    else "smear"
                )
                chain = (
                    "format=rgba,"
                    f"rgbashift=rh={red_dx}:rv={red_dy}:"
                    f"bh={blue_dx}:bv={blue_dy}:edge={edge}"
                )
                jitter = _bounded(
                    effect.get("jitter", 0.0), 0.0, 0.0, 1.0
                )
                if jitter > 0.001:
                    jitter_rate = _bounded(
                        effect.get("jitter_rate", 12.0), 12.0, 1.0, 30.0
                    )
                    jitter_expression = (
                        f"lt(mod(t*{jitter_rate:.3f}\\,1)\\,"
                        f"{max(0.02, jitter):.3f})"
                    )
                    chain += f":enable='gt({jitter_expression}\\,0.025)'"
                filters.append(chain)
        elif effect_type == "blur":
            radius = int(
                round(
                    _bounded(effect.get("radius", 5.0), 5.0, 0.0, 32.0)
                    * strength
                )
            )
            radius = max(0, min(32, radius))
            if radius > 0:
                passes = int(
                    round(_bounded(effect.get("passes", 1.0), 1.0, 1.0, 3.0))
                )
                passes = max(1, min(3, passes))
                mode = str(effect.get("blur_mode", "box") or "box").lower()
                if mode not in {
                    "box",
                    "gaussian",
                    "directional",
                    "zoom",
                    "radial",
                }:
                    mode = "box"
                if mode == "gaussian":
                    filters.append(
                        f"gblur=sigma={max(0.1, radius * 0.45):.3f}:steps={passes}{strength_gate}"
                    )
                elif mode in {"directional", "zoom", "radial"}:
                    angle = _bounded(effect.get("angle", 45.0), 45.0, 0.0, 360.0)
                    if mode in {"zoom", "radial"}:
                        center_x = _bounded(
                            effect.get("center_x", 0.5), 0.5, 0.0, 1.0
                        )
                        center_y = _bounded(
                            effect.get("center_y", 0.5), 0.5, 0.0, 1.0
                        )
                        offset_x = center_x - 0.5
                        offset_y = center_y - 0.5
                        if abs(offset_x) > 0.001 or abs(offset_y) > 0.001:
                            angle = (
                                math.degrees(math.atan2(offset_y, offset_x)) + 360.0
                            ) % 360.0
                    filters.append(
                        f"dblur=angle={angle:.3f}:radius={float(radius):.3f}{strength_gate}"
                    )
                else:
                    filters.append(f"boxblur={radius}:{passes}{strength_gate}")
        elif effect_type == "sharpen":
            sharpness = (
                _bounded(effect.get("sharpness"), 1.0, 0.1, 3.0)
                if "sharpness" in effect
                else _bounded(strength, strength, 0.1, 3.0)
            )
            kernel = int(
                round(_bounded(effect.get("kernel", 5.0), 5.0, 3.0, 11.0))
            )
            if kernel % 2 == 0:
                kernel += 1
            kernel = max(3, min(11, kernel))
            chroma = _bounded(effect.get("chroma", 0.0), 0.0, 0.0, 3.0)
            threshold = _bounded(
                effect.get("threshold", 0.0), 0.0, 0.0, 1.0
            )
            if threshold > 0.001:
                sharpness *= 1.0 - 0.45 * threshold
                chroma *= 1.0 - 0.70 * threshold
            filters.append(
                f"unsharp={kernel}:{kernel}:{sharpness:.3f}:"
                f"{kernel}:{kernel}:{chroma:.3f}"
            )
        elif effect_type == "grayscale":
            filters.append("hue=s=0")
        elif effect_type == "sepia":
            filters.append(
                "colorchannelmixer=.393:.769:.189:0:.349:.686:.168:0:.272:.534:.131"
            )
        elif effect_type == "invert":
            filters.append("negate")
        elif effect_type == "saturate":
            if strength_expression is not None:
                filters.append(f"eq=saturation='1+({strength_expression})':eval=frame")
                continue
            saturation = (
                _bounded(effect.get("saturation"), 2.0, 0.0, 4.0)
                if "saturation" in effect
                else _bounded(1.0 + strength, 2.0, 0.0, 4.0)
            )
            filters.append(f"eq=saturation={saturation:.3f}")
        elif effect_type == "brightness_contrast":
            if strength_expression is not None:
                filters.append(
                    f"eq=brightness='0.18*(({strength_expression})-1)':"
                    f"contrast='max(0.1\\,1+0.45*(({strength_expression})-1))':eval=frame"
                )
                continue
            brightness = _bounded(
                effect.get("brightness", 0.18 * (strength - 1.0)), 0.0, -0.6, 0.6
            )
            contrast = _bounded(
                effect.get("contrast", 1.0 + 0.45 * (strength - 1.0)), 1.0, 0.1, 3.0
            )
            filters.append(f"eq=brightness={brightness:.3f}:contrast={contrast:.3f}")
        elif effect_type == "exposure":
            if strength_expression is not None:
                filters.append(f"eq=brightness='0.28*(({strength_expression})-1)':eval=frame")
                continue
            brightness = _bounded(
                effect.get("brightness", 0.28 * (strength - 1.0)), 0.0, -0.8, 0.8
            )
            filters.append(f"eq=brightness={brightness:.4f}")
        elif effect_type == "gamma":
            gamma = _bounded(effect.get("gamma", 0.65 + strength * 0.35), 1.0, 0.1, 3.0)
            filters.append(f"eq=gamma={gamma:.4f}")
        elif effect_type == "hue_shift":
            if strength_expression is not None:
                filters.append(f"hue=h='180.0*(({strength_expression})-1)'")
                continue
            degrees = _bounded(
                effect.get("degrees", 180.0 * (strength - 1.0)), 0.0, -360.0, 360.0
            )
            filters.append(f"hue=h={degrees:.4f}")
        elif effect_type == "temperature":
            shift = _bounded(
                effect.get("temperature_shift", strength - 1.0), 0.0, -1.0, 1.0
            )
            tint = _bounded(effect.get("tint", 0.0), 0.0, -1.0, 1.0)
            filters.append(
                f"colorbalance=rs={0.1 * shift:.3f}:bs={-0.1 * shift:.3f}:"
                f"gs={0.08 * tint:.3f}:gm={0.05 * tint:.3f}"
            )
        elif effect_type == "grain":
            base_amount = int(
                round(
                    _bounded(
                        effect.get("noise", strength * 10.0),
                        strength * 10.0,
                        0.0,
                        30.0,
                    )
                )
            )
            opacity = _bounded(
                effect.get("blend_opacity", 1.0), 1.0, 0.0, 1.0
            )
            amount = int(round(base_amount * opacity))
            if amount > 0:
                flag_parts: list[str] = []
                if _bounded(effect.get("temporal", 1.0), 1.0, 0.0, 1.0) >= 0.5:
                    flag_parts.append("t")
                if _bounded(effect.get("uniform", 1.0), 1.0, 0.0, 1.0) >= 0.5:
                    flag_parts.append("u")
                flags = "+".join(flag_parts) if flag_parts else "u"
                seed = int(
                    round(
                        _bounded(
                            effect.get("seed", 0.0), 0.0, 0.0, 999_999.0
                        )
                    )
                )
                seed_part = f":all_seed={seed}" if seed > 0 else ""
                filters.append(f"noise=alls={amount}:allf={flags}{seed_part}{strength_gate}")
        elif effect_type == "glow":
            if strength > 0.001:
                radius = (
                    _bounded(effect.get("glow_radius", 10.0), 10.0, 0.0, 32.0)
                    * strength
                )
                if radius > 0.05:
                    enabled = (f":enable='gt({strength_expression}\\,0.025)'"
                               if strength_expression is not None else "")
                    filters.append(f"gblur=sigma={radius * 0.45:.3f}:steps=2{enabled}")
                intensity_base = _bounded(
                    effect.get("glow_intensity", 0.65), 0.65, 0.0, 2.0
                )
                intensity_curve = _effect_parameter_curve(
                    clip, effect, "glow_intensity", intensity_base
                )
                intensity = intensity_base * min(1.0, strength)
                if intensity_curve is not None or strength_expression is not None:
                    strength_term = (f"min(1\\,({strength_expression}))"
                                     if strength_expression is not None
                                     else f"{min(1.0, strength):.6f}")
                    amount = f"(({intensity_curve or _fmt(intensity_base)})*{strength_term})"
                    filters.append(
                        f"eq=brightness='min(0.45\\,0.16*{amount})':"
                        f"contrast='1+0.18*{amount}':"
                        f"saturation='1+0.12*{amount}':eval=frame"
                    )
                elif intensity > 0.001:
                    filters.append(
                        f"eq=brightness={min(0.45, 0.16 * intensity):.3f}:"
                        f"contrast={1.0 + 0.18 * intensity:.3f}:"
                        f"saturation={1.0 + 0.12 * intensity:.3f}"
                    )
                color_mix = (
                    _bounded(effect.get("color_mix", 0.0), 0.0, 0.0, 1.0)
                    * min(1.0, strength)
                )
                if color_mix > 0.001:
                    hue, saturation, lightness = _hex_hsl(
                        effect.get("glow_color", "#ffffff")
                    )
                    enabled = (f":enable='gt({strength_expression}\\,0.025)'"
                               if strength_expression is not None else "")
                    filters.append(
                        f"colorize=hue={hue:.3f}:saturation={saturation:.3f}:"
                        f"lightness={lightness:.3f}:mix={color_mix:.3f}{enabled}"
                    )
        elif effect_type == "pixelate":
            mix = _bounded(effect.get("mix", 1.0), 1.0, 0.0, 1.0)
            pixel_size = _bounded(
                effect.get("pixel_size", 16.0), 16.0, 1.0, 128.0
            )
            size = 1 + int(round((pixel_size - 1.0) * strength * mix))
            if strength > 0.001 and size > 1:
                mode = str(effect.get("pixel_mode", "avg") or "avg").lower()
                if mode not in {"avg", "min", "max"}:
                    mode = "avg"
                filters.append(f"pixelize=w={size}:h={size}:m={mode}{strength_gate}")
        elif effect_type == "posterize":
            mix = _bounded(effect.get("mix", 1.0), 1.0, 0.0, 1.0)
            if strength > 0.001 and mix > 0.001:
                requested = int(
                    round(_bounded(effect.get("levels", 32.0), 32.0, 2.0, 256.0))
                )
                levels = max(
                    2,
                    min(
                        256,
                        int(round(256 - (256 - requested) * strength * mix)),
                    ),
                )
                steps = int(
                    round(_bounded(effect.get("steps", 2.0), 2.0, 1.0, 8.0))
                )
                seed = int(
                    round(
                        _bounded(
                            effect.get("seed", 0.0), 0.0, 0.0, 999_999.0
                        )
                    )
                )
                mode = str(
                    effect.get("posterize_mode", "color") or "color"
                ).lower()
                if mode not in {"color", "luma"}:
                    mode = "color"
                if mode == "luma":
                    filters.append("hue=s=0")
                filters.append(
                    f"elbg=codebook_length={levels}:nb_steps={steps}:seed={seed}"
                )
        elif effect_type == "edge_detect":
            if strength > 0.01:
                low_default = max(0.01, min(0.30, 0.04 + strength * 0.04))
                high_default = max(0.05, min(0.80, 0.18 + strength * 0.12))
                low = _bounded(
                    effect.get("low_threshold", low_default),
                    low_default,
                    0.01,
                    0.5,
                )
                high = _bounded(
                    effect.get("high_threshold", high_default),
                    high_default,
                    0.05,
                    1.0,
                )
                high = max(low, high)
                mode = str(effect.get("edge_mode", "wires") or "wires").lower()
                if mode not in {"wires", "color", "canny"}:
                    mode = "wires"
                ffmpeg_mode = "colormix" if mode == "color" else mode
                filters.append(
                    f"edgedetect=mode={ffmpeg_mode}:low={low:.3f}:high={high:.3f}"
                )
                mix = _bounded(effect.get("mix", 1.0), 1.0, 0.0, 1.0)
                if mix < 0.999:
                    filters.append(
                        f"eq=contrast={max(0.1, mix):.3f}:"
                        f"brightness={0.04 * (1.0 - mix):.3f}"
                    )
        elif effect_type == "emboss":
            if strength > 0.01:
                low = _bounded(
                    effect.get("low_threshold", 0.08), 0.08, 0.01, 0.5
                )
                high = _bounded(
                    effect.get("high_threshold", 0.36), 0.36, 0.05, 1.0
                )
                high = max(low, high)
                contrast = _bounded(
                    effect.get("contrast", 1.12), 1.12, 0.1, 3.0
                )
                mode = str(effect.get("edge_mode", "color") or "color").lower()
                if mode not in {"wires", "color", "canny"}:
                    mode = "color"
                ffmpeg_mode = "colormix" if mode == "color" else mode
                mix = _bounded(effect.get("mix", 1.0), 1.0, 0.0, 1.0)
                filters.append(
                    f"edgedetect=mode={ffmpeg_mode}:low={low:.3f}:high={high:.3f},"
                    f"eq=contrast={contrast * max(0.1, mix):.3f}"
                )
        elif effect_type == "lens_distortion":
            if strength > 0.001:
                amount = (
                    _bounded(effect.get("distortion", 0.25), 0.25, 0.0, 1.0)
                    * strength
                )
                edge = (
                    _bounded(effect.get("edge_stretch", 0.0), 0.0, -1.0, 1.0)
                    * strength
                )
                if amount > 0.001 or abs(edge) > 0.001:
                    mode = str(
                        effect.get("lens_mode", "barrel") or "barrel"
                    ).lower()
                    if mode not in {"barrel", "pincushion"}:
                        mode = "barrel"
                    sign = -1.0 if mode == "barrel" else 1.0
                    cx = _bounded(
                        effect.get("center_x", 0.5), 0.5, 0.0, 1.0
                    )
                    cy = _bounded(
                        effect.get("center_y", 0.5), 0.5, 0.0, 1.0
                    )
                    k1 = max(-1.0, min(1.0, sign * amount * 0.65))
                    k2 = max(-1.0, min(1.0, sign * edge * 0.35))
                    filters.append(
                        f"lenscorrection=cx={cx:.3f}:cy={cy:.3f}:"
                        f"k1={k1:.3f}:k2={k2:.3f}:i=bilinear:fc=black@0"
                    )
        elif effect_type == "mirror":
            if strength > 0.001:
                mode = str(
                    effect.get("mirror_mode", "horizontal") or "horizontal"
                ).lower()
                if mode not in {"horizontal", "vertical", "quadrant"}:
                    mode = "horizontal"
                center = _bounded(
                    effect.get("split_center", 0.5), 0.5, 0.0, 1.0
                )
                filters.append(_mirror_geq_filter(mode, center))
        elif effect_type == "key_color":
            color = str(effect.get("color", "#00ff00"))
            similarity = _bounded(
                effect.get("similarity", 0.25), 0.25, 0.01, 1.0
            )
            blend = _bounded(effect.get("blend", 0.05), 0.05, 0.0, 1.0)
            filters.append(
                "format=rgba,"
                f"colorkey=0x{color[1:].upper()}:{similarity:.3f}:{blend:.3f}"
            )
            key_mode = str(effect.get("key_mode", "transparent")).lower()
            spill = _bounded(effect.get("spill_suppression", 0.0), 0.0, 0.0, 1.0)
            if spill > 0.001 and key_mode in {"transparent", "invert"}:
                red, green, blue = (
                    int(color[offset : offset + 2], 16) for offset in (1, 3, 5)
                )
                # Donor spill suppression adjusts the key's dominant channel,
                # leaving the keyed alpha intact. Green wins a tie, then red.
                channel = (
                    "g" if green >= red and green >= blue
                    else "r" if red >= green and red >= blue else "b"
                )
                filters.append(
                    f"colorbalance={channel}s={-0.10 * spill:.3f}:"
                    f"{channel}m={-0.05 * spill:.3f}"
                )
            if key_mode in {"invert", "inverse_matte"}:
                filters.append(
                    "geq=r='r(X,Y)':g='g(X,Y)':b='b(X,Y)':a='255-alpha(X,Y)'"
                )
            if key_mode in {"matte", "inverse_matte"}:
                # A matte is an opaque grayscale view of the final key mask.
                # GEQ offers several planar outputs; pin alpha before extraction.
                filters.append("format=rgba,alphaextract,format=rgba")
        elif effect_type == "glitch":
            if strength > 0.001:
                rate = _bounded(effect.get("rate", 9.0), 9.0, 0.5, 30.0)
                seed = int(round(_bounded(effect.get("seed", 0.0), 0.0, 0.0, 999_999.0)))
                phase = (seed % 997) / 997.0
                burst = max(0.02, min(0.95, _bounded(effect.get("line_tears", 0.45), 0.45, 0.0, 1.0) * strength))
                gate = f"lt(mod(t*{rate:.3f}+{phase:.3f}\\,1)\\,{burst:.3f})"
                if strength_expression is not None:
                    gate = f"({gate})*gt({strength_expression}\\,0.025)"
                chroma = int(round(_bounded(effect.get("chroma_shift", 12.0), 12.0, 0.0, 64.0) * strength))
                block = max(1, int(round(_bounded(effect.get("block_shift", 18.0), 18.0, 0.0, 64.0) * strength)))
                dropout = _bounded(effect.get("dropout", 0.25), 0.25, 0.0, 1.0) * min(1.0, strength)
                if chroma:
                    filters.append(f"format=rgba,rgbashift=rh={chroma}:bh={-chroma}:edge=wrap:enable='{gate}'")
                # GEQ's T is frame time; drawbox's coordinate t means thickness.
                x = f"(mod(T*{rate * 37.17:.3f}\\,W)-W/2)"
                y = f"mod(T*{rate * 97.13 + phase * 23.0:.3f}\\,H)"
                mask = (f"gte(X\\,{x})*lt(X\\,{x}+W)*"
                        f"gte(Y\\,{y})*lt(Y\\,{y}+{block})*"
                        f"lt(mod(T*{rate:.3f}+{phase:.3f}\\,1)\\,{burst:.3f})")
                blend = f"({0.20 + dropout * 0.55:.3f}*{mask})"
                filters.append("format=gbrap,geq=" + ":".join(
                    [f"{c}='{c}(X,Y)+(255-{c}(X,Y))*{blend}'" for c in "rgb"]
                    + ["a='alpha(X,Y)'"]
                ) + strength_gate)
                if dropout > 0.001:
                    noise = int(round(dropout * 24))
                    filters.append(f"noise=c0s={noise}:c1s={noise}:c2s={noise}:c3s=0:all_seed={seed}:allf=t+u:enable='{gate}'")
        elif effect_type == "vhs_damage":
            if strength > 0.001:
                noise = int(round(_bounded(effect.get("noise", 12.0), 12.0, 0.0, 30.0) * min(1.0, strength)))
                if noise:
                    filters.append(f"format=gbrap,noise=c0s={noise}:c1s={noise}:c2s={noise}:c3s=0:allf=t+u{strength_gate}")
                opacity = _bounded(effect.get("line_opacity", 0.18), 0.18, 0.0, 0.8) * min(1.0, strength)
                roll = _bounded(effect.get("roll_speed", 12.0), 12.0, -60.0, 60.0)
                smear = int(round(_bounded(effect.get("chroma_smear", 10.0), 10.0, 0.0, 64.0) * strength))
                wobble = _bounded(effect.get("tape_wobble", 0.35), 0.35, 0.0, 1.0) * strength
                bars = _bounded(effect.get("tracking_bars", 0.25), 0.25, 0.0, 1.0) * min(1.0, strength)
                if opacity > 0.001:
                    row = f"(Y-T*{roll:.3f})"
                    gain = f"(1-{opacity:.3f}*lt({row}-4*floor({row}/4)\\,1))"
                    filters.append("format=gbrap,geq=" + ":".join(
                        [f"{c}='{c}(X,Y)*{gain}'" for c in "rgb"] + ["a='alpha(X,Y)'"]
                    ) + strength_gate)
                if smear:
                    filters.append(f"format=rgba,rgbashift=rh={smear}:bh={-max(1, smear // 2)}:edge=smear{strength_gate}")
                if bars > 0.001:
                    y = f"mod(T*{18.0 + wobble * 35.0:.3f}\\,H)"
                    height = max(2, int(round(4 + 16 * bars)))
                    blend = f"({0.10 + bars * 0.35:.3f}*gte(Y\\,{y})*lt(Y\\,{y}+{height}))"
                    filters.append("format=gbrap,geq=" + ":".join(
                        [f"{c}='{c}(X,Y)+(255-{c}(X,Y))*{blend}'" for c in "rgb"]
                        + ["a='alpha(X,Y)'"]
                    ) + strength_gate)
                filters.append(f"eq=saturation={max(0.1, 1.0 - 0.18 * strength):.3f}:contrast={1.0 + 0.08 * strength:.3f}{strength_gate}")
        elif effect_type == "rgb_jitter":
            if strength > 0.001:
                amount = int(round(_bounded(effect.get("split_amount", 12.0), 12.0, 0.0, 48.0) * strength))
                if amount > 0:
                    rate = _bounded(effect.get("jitter_rate", 12.0), 12.0, 1.0, 30.0)
                    burst = _bounded(effect.get("burst_width", 0.35), 0.35, 0.02, 1.0)
                    edge = "wrap" if _bounded(effect.get("edge_wrap", 0.0), 0.0, 0.0, 1.0) >= 0.5 else "smear"
                    gate = f"lt(mod(t*{rate:.3f}\\,1)\\,{burst:.3f})"
                    if strength_expression is not None:
                        gate = f"({gate})*gt({strength_expression}\\,0.025)"
                    filters.append("format=rgba,"
                        f"rgbashift=rh={amount}:rv={amount // 3}:bh={-amount}:bv={-(amount // 3)}:"
                        f"edge={edge}:enable='{gate}'")
        elif effect_type == "echo_trails":
            if controls := _echo_trail_controls({**effect, "strength": strength}):
                frames, decay, mix, mode = controls
                weights = " ".join(f"{weight:.3f}" for weight in
                                   [1.0, *(max(0.02, decay ** n * mix) for n in range(1, frames))])
                # Automatic normalization uses the actual rounded weights.
                # The donor supplied their sum as scale, amplifying every frame.
                filters.append(f"format=gbrap,tmix=frames={frames}:weights='{weights}':scale=0{strength_gate}")
                if mode == "ghost":
                    # tblend consumes the first frame. One cloned leading frame
                    # and a local timestamp reset preserve frame count and sync.
                    filters.append("tpad=start=1:start_mode=clone,"
                                   f"tblend=all_mode=screen:all_opacity={min(0.85, mix):.3f}{strength_gate},setpts=PTS-STARTPTS")
                elif mode == "darken":
                    filters.append(f"lagfun=decay={max(0.01, decay):.3f}{strength_gate}")
        elif effect_type == "scanlines":
            spacing = int(
                round(_bounded(effect.get("spacing", 4.0), 4.0, 2.0, 24.0))
            )
            opacity_default = max(0.0, min(0.35, strength * 0.16))
            opacity = _bounded(
                effect.get("line_opacity", opacity_default),
                opacity_default,
                0.0,
                0.8,
            )
            if opacity > 0.0:
                thickness = int(
                    round(
                        _bounded(effect.get("thickness", 1.0), 1.0, 1.0, 6.0)
                    )
                )
                speed = _bounded(
                    effect.get("scroll_speed", 0.0), 0.0, -60.0, 60.0
                )
                flicker = _bounded(effect.get("flicker", 0.0), 0.0, 0.0, 1.0)
                enable = (
                    f":enable='(gt(1-{flicker:.3f}+{flicker:.3f}*"
                    f"sin(t*47.31)\\,0.18))'"
                    if flicker > 0.001
                    else ""
                )
                if abs(speed) > 0.001:
                    # drawgrid's x/y `t` is thickness, not frame time. GEQ's T
                    # advances per frame, and floor wrapping supports both
                    # scroll directions without changing the line width.
                    y = f"(Y-T*{speed:.3f})"
                    row = f"({y}-{spacing}*floor({y}/{spacing}))"
                    mask = f"lt({row}\\,{thickness})"
                    if flicker > 0.001:
                        mask += (f"*gt(1-{flicker:.3f}+{flicker:.3f}*"
                                 "sin(T*47.31)\\,0.18)")
                    gain = f"(1-{opacity:.3f}*{mask})"
                    filters.append("format=gbrap,geq=" + ":".join(
                        [f"{channel}='{channel}(X,Y)*{gain}'" for channel in "rgb"]
                        + ["a='alpha(X,Y)'"]
                    ))
                else:
                    filters.append(
                        f"drawgrid=x=0:y=0:width=iw:height={spacing}:"
                        f"thickness={thickness}:color=black@{opacity:.3f}{enable}"
                    )
                split_px = int(
                    round(
                        _bounded(effect.get("rgb_split", 0.0), 0.0, 0.0, 16.0)
                    )
                )
                if split_px > 0:
                    filters.append(
                        "format=rgba,"
                        f"rgbashift=rh={split_px}:bh={-split_px}:edge=smear{enable}"
                    )
    if beat_projection is not None:
        filters.extend(_manual_beat_effect_filters(beat_projection))
    return filters


def _fit_filters(
    clip: Mapping[str, Any], output: Mapping[str, Any], width: int, height: int
) -> list[str]:
    transform = bridge_anim.normalize_transform(
        clip.get("transform") if isinstance(clip.get("transform"), Mapping) else None
    )
    fit = str(transform["fit"])
    if fit == "output":
        fit = _output_fit_mode(output)
    flags = {
        "fast": "fast_bilinear",
        "bilinear": "bilinear",
        "bicubic": "bicubic",
        "lanczos": "lanczos",
        "spline": "spline",
        "hq": "lanczos",
        "ai": "lanczos",
        "auto": "lanczos",
    }.get(str(output.get("scale_quality", "lanczos") or "lanczos").lower(), "lanczos")
    if fit in {"original", "manual"}:
        filters = [f"scale=ceil(iw/2)*2:ceil(ih/2)*2:flags={flags}"]
    elif fit in {"cover", "stretch"}:
        if fit == "stretch":
            filters = [f"scale={width}:{height}:flags={flags}"]
        else:
            filters = [
                f"scale={width}:{height}:force_original_aspect_ratio=increase:flags={flags}",
                f"crop={width}:{height}",
            ]
    else:
        filters = [
            f"scale={width}:{height}:force_original_aspect_ratio=decrease:flags={flags}",
            f"format=rgba,pad={width}:{height}:(ow-iw)/2:(oh-ih)/2:color=black@0",
        ]
    left = _bounded(transform["crop_left"], 0.0, 0.0, 0.95)
    right = _bounded(transform["crop_right"], 0.0, 0.0, 0.95)
    top = _bounded(transform["crop_top"], 0.0, 0.0, 0.95)
    bottom = _bounded(transform["crop_bottom"], 0.0, 0.0, 0.95)
    if left + right >= 0.98 or top + bottom >= 0.98:
        raise VmeFfmpegCompileError("transform crop removes the complete visual frame")
    if left or right or top or bottom:
        filters.append(
            "crop="
            f"iw*{1.0 - left - right:.6f}:ih*{1.0 - top - bottom:.6f}:"
            f"iw*{left:.6f}:ih*{top:.6f}"
        )
    return filters


def _output_fit_mode(output: Mapping[str, Any]) -> str:
    requested = str(output.get("fit_mode", "auto") or "auto").lower()
    if requested in {"auto", "fit", "letterbox", "contain"}:
        return "contain"
    if requested in {"fill", "cover"}:
        return "cover"
    if requested == "stretch":
        return "stretch"
    raise VmeFfmpegCompileError("output.fit_mode is unsupported")


def _freeze_at_zero(clip: Mapping[str, Any]) -> dict[str, Any]:
    frozen = copy.deepcopy(dict(clip))
    transform = bridge_anim.normalize_transform(
        frozen.get("transform")
        if isinstance(frozen.get("transform"), Mapping)
        else None
    )
    for property_name in (
        "transform.opacity",
        "transform.rotation",
        "transform.scale",
        "transform.scale_x",
        "transform.scale_y",
        "transform.x",
        "transform.y",
    ):
        points = _keyframe_points(frozen, property_name)
        if points:
            transform[property_name.split(".", 1)[1]] = (
                bridge_anim.evaluate_keyframe_points(
                    property_name,
                    points,
                    0.0,
                    default_value=transform[property_name.split(".", 1)[1]],
                )
            )
    frozen["transform"] = transform
    # Keep these animated effects on their animation path during pre-roll.
    # Converting flash back to a static effect would restart cyclic flashing.
    constant_effect_groups = []
    for effect in [*(frozen.get("track_effects") or []), *(frozen.get("effects") or [])]:
        group = _animated_effect_group(frozen, effect)
        if group is not None:
            initial = bridge_anim.evaluate_keyframe_points(
                group["property"], group["points"], 0.0,
                default_value=effect.get("strength", 1.0),
            )
            _, peak = _effect_curve(frozen, effect, _bounded(effect.get("strength", 1.0), 1.0, 0.0, 2.0))
            effect["strength"] = peak
            constant_effect_groups.append({**group, "points": [{"time": 0.0, "value": initial}]})
        for parameter in ("rate", "zoom", "glow_intensity", "offset", "angle"):
            property_name = str(effect.get("type", "")).lower() + "." + parameter
            group = _animated_effect_group(frozen, effect, property_name)
            if group is not None:
                limits = bridge_anim.keyframe_target_defaults(property_name)
                assert limits is not None
                initial = bridge_anim.evaluate_keyframe_points(
                    property_name, group["points"], 0.0,
                    default_value=effect.get(parameter, limits["default"]),
                )
                constant_effect_groups.append({**group, "points": [{"time": 0.0, "value": initial}]})
    frozen["keyframes"] = constant_effect_groups
    return frozen


def _video_fps_filters(clip_type: str, output: Mapping[str, Any], fps: float,
                       source_fps: float | None, duration: float) -> list[str]:
    if clip_type != "video" or output.get("fps_interpolation") != "minterpolate":
        return [f"fps={fps:.6f}"]
    if source_fps is None or source_fps <= 0:
        raise VmeFfmpegCompileError("Frame interpolation requires a verified video frame rate")
    if fps <= source_fps + 0.5:
        return [f"fps={fps:.6f}"]
    # Donor _fps_chain, with bounded look-ahead padding so the filter cannot
    # drop the clip's last frames. Trim padding before effects/compositing.
    return [f"tpad=stop_mode=clone:stop_duration={2 / source_fps:.6f}",
            f"minterpolate=fps={fps:.6f}:mi_mode=mci:mc_mode=aobmc:me_mode=bidir:vsbmc=1",
            f"trim=duration={duration:.6f}", "setpts=PTS-STARTPTS"]


def _clip_speed(clip: Mapping[str, Any]) -> float:
    raw = clip.get("speed")
    if raw is None:
        return 1.0
    if isinstance(raw, bool) or not isinstance(raw, (int, float)) or not math.isfinite(float(raw)):
        raise VmeFfmpegCompileError("clip speed must be a finite number")
    speed = float(raw)
    if speed < 0.25 or speed > 4.0:
        raise VmeFfmpegCompileError("clip speed must be between 0.25 and 4.0")
    return speed


def _atempo_chain(speed: float) -> str:
    """Build chained FFmpeg atempo filters (each stage bounded in [0.5, 2.0])."""
    stages: list[str] = []
    remaining = float(speed)
    while remaining > 2.0 + 1e-6:
        stages.append("atempo=2.0")
        remaining /= 2.0
    while remaining < 0.5 - 1e-6:
        stages.append("atempo=0.5")
        remaining /= 0.5
    if abs(remaining - 1.0) > 1e-4:
        stages.append(f"atempo={remaining:.6f}")
    return ",".join(stages)


def _focus_rect_filters(
    clip: Mapping[str, Any], *, width: int, height: int, duration: float
) -> list[str]:
    rect = clip.get("focus_rect")
    if rect is None:
        return []
    if not isinstance(rect, Mapping):
        raise VmeFfmpegCompileError("clip focus_rect must be an object")
    rx = _number(rect.get("x"), "focus_rect.x", 0.0, 0.95)
    ry = _number(rect.get("y"), "focus_rect.y", 0.0, 0.95)
    rw = _number(rect.get("w"), "focus_rect.w", 0.15, 1.0)
    rh = _number(rect.get("h"), "focus_rect.h", 0.15, 1.0)
    if rx + rw > 1.001 or ry + rh > 1.001:
        raise VmeFfmpegCompileError("focus_rect must lie within normalized [0, 1] frame bounds")
    zoom = min(4.0, max(1.05, min(1.0 / rw, 1.0 / rh)))
    ease_in = _bounded(rect.get("ease_in_s", min(0.6, duration * 0.2)), 0.5, 0.0, max(0.05, duration * 0.45))
    ease_out = _bounded(rect.get("ease_out_s", min(0.6, duration * 0.2)), 0.5, 0.0, max(0.05, duration * 0.45))
    cx = rx + rw * 0.5
    cy = ry + rh * 0.5
    ramp_in_u = "1" if ease_in <= 0.001 else f"min(1\\,max(0\\,t/{ease_in:.6f}))"
    ramp_out_u = "1" if ease_out <= 0.001 else f"min(1\\,max(0\\,({duration:.6f}-t)/{ease_out:.6f}))"
    ramp_in = "1" if ease_in <= 0.001 else f"({ramp_in_u}*{ramp_in_u}*(3-2*{ramp_in_u}))"
    ramp_out = "1" if ease_out <= 0.001 else f"({ramp_out_u}*{ramp_out_u}*(3-2*{ramp_out_u}))"
    prog = f"({ramp_in}*{ramp_out})"
    scale_expr = f"(1+({zoom - 1.0:.6f})*{prog})"
    scaled_w = f"max({width}\\,trunc({width}*{scale_expr}/2)*2)"
    scaled_h = f"max({height}\\,trunc({height}*{scale_expr}/2)*2)"
    # FFmpeg's vf_crop keeps iw/ih fixed to config_input dimensions even when
    # upstream scale=...:eval=frame changes frame size per frame, which would
    # clamp min(iw-width, ...) to 0 (top-left). Compute crop offsets against the
    # animated scaled dimensions directly so focus_rect tracks (cx, cy) cleanly.
    return [
        f"scale=w='max({width}\\,trunc(iw*{scale_expr}/2)*2)':"
        f"h='max({height}\\,trunc(ih*{scale_expr}/2)*2)':flags=lanczos:eval=frame",
        f"crop=w={width}:h={height}:"
        f"x='max(0\\,min({scaled_w}-{width}\\,({cx:.6f}*{scaled_w}-{width}/2)*{prog}))':"
        f"y='max(0\\,min({scaled_h}-{height}\\,({cy:.6f}*{scaled_h}-{height}/2)*{prog}))'",
    ]


def _normalize_audio_ducking(timeline: Mapping[str, Any]) -> dict[str, Any] | None:
    raw = timeline.get("audio_ducking")
    if raw is None:
        return None
    if not isinstance(raw, Mapping):
        raise VmeFfmpegCompileError("timeline.audio_ducking must be an object")
    if not bool(raw.get("enabled", False)):
        return None
    return {
        "enabled": True,
        "threshold": _bounded(raw.get("threshold", 0.03), 0.03, 0.005, 0.5),
        "ratio": _bounded(raw.get("ratio", 6.0), 6.0, 1.5, 20.0),
        "attack_ms": _bounded(raw.get("attack_ms", 40.0), 40.0, 5.0, 500.0),
        "release_ms": _bounded(raw.get("release_ms", 280.0), 280.0, 30.0, 2000.0),
        "makeup": _bounded(raw.get("makeup", 1.0), 1.0, 1.0, 4.0),
    }


def _visual_chain(
    clip: Mapping[str, Any],
    *,
    input_index: int,
    output: Mapping[str, Any],
    width: int,
    height: int,
    fps: float,
    duration: float,
    source_start: float,
    source_end: float,
    prepad_seconds: float,
    source_fps: float | None,
    label_stem: str,
    intro: tuple[str, float],
    outro: tuple[str, float],
    beat_projection: ManualBeatClipProjection | None = None,
) -> list[str]:
    clip_type = str(clip.get("type", "video") or "video").lower()
    speed = _clip_speed(clip)
    if clip_type == "image":
        source = f"[{input_index}:v]trim=duration={duration:.6f},setpts=PTS-STARTPTS"
    else:
        source = (
            f"[{input_index}:v]trim=start={source_start:.6f}:end={source_end:.6f},"
            "setpts=PTS-STARTPTS"
        )
        if abs(speed - 1.0) > 1e-4:
            source += f",setpts=PTS/{speed:.6f}"
        if prepad_seconds > 0:
            source += f",tpad=start_mode=clone:start_duration={prepad_seconds:.6f}"
        source += f",trim=duration={duration:.6f},setpts=PTS-STARTPTS"
    keyed = any(
        isinstance(effect, Mapping)
        and effect.get("enabled", True) is not False
        and str(effect.get("type", "") or "").lower() == "key_color"
        for effect in [*(clip.get("track_effects") or []), *(clip.get("effects") or [])]
    )
    fit_filters = _fit_filters(clip, output, width, height)
    focus_filters = _focus_rect_filters(clip, width=width, height=height, duration=duration)
    effect_filters = _effect_filters(clip, beat_projection)
    padding_index = next(
        (index for index, item in enumerate(fit_filters)
         if keyed and item.startswith("format=rgba,pad=")),
        None,
    )
    fps_filters = _video_fps_filters(clip_type, output, fps, source_fps, duration)
    if padding_index is None:
        filters = [*fps_filters, *fit_filters, *focus_filters, "setsar=1", *effect_filters]
    else:
        # Colorkey replaces the incoming alpha, including transparent pad
        # pixels. Key the fitted picture before adding transparent letterbox
        # pixels so lower tracks remain visible outside its aspect ratio.
        filters = [*fps_filters, *fit_filters[:padding_index],
                   *effect_filters, *fit_filters[padding_index:], *focus_filters, "setsar=1"]
    in_type, in_duration = intro
    if in_type != "cut":
        color = {"fadeblack": "black", "fadewhite": "white"}.get(in_type)
        if keyed and color is not None:
            filters.append(_keyed_color_fade(
                color=color, direction="in", fade_duration=in_duration,
                clip_duration=duration,
            ))
        else:
            fade = f"fade=t=in:st=0:d={in_duration:.6f}"
            if keyed:
                fade += ":alpha=1"
            filters.append(fade if color is None else f"{fade}:color={color}")
    out_type, out_duration = outro
    if out_type != "cut":
        color = {"fadeblack": "black", "fadewhite": "white"}.get(out_type)
        if keyed and color is not None:
            filters.append(_keyed_color_fade(
                color=color, direction="out", fade_duration=out_duration,
                clip_duration=duration,
            ))
        else:
            fade = f"fade=t=out:st={max(0.0, duration - out_duration):.6f}:d={out_duration:.6f}"
            if keyed:
                fade += ":alpha=1"
            filters.append(fade if color is None else f"{fade}:color={color}")
    transform = bridge_anim.normalize_transform(
        clip.get("transform") if isinstance(clip.get("transform"), Mapping) else None
    )
    scale, scale_dynamic = _curve(
        clip,
        "transform.scale",
        float(transform["scale"]),
        duration,
        beat_projection=beat_projection,
    )
    scale_x, scale_x_dynamic = _curve(
        clip,
        "transform.scale_x",
        float(transform["scale_x"]),
        duration,
        beat_projection=beat_projection,
    )
    scale_y, scale_y_dynamic = _curve(
        clip,
        "transform.scale_y",
        float(transform["scale_y"]),
        duration,
        beat_projection=beat_projection,
    )
    if (
        scale_dynamic
        or scale_x_dynamic
        or scale_y_dynamic
        or any(
            abs(float(transform[name]) - 1.0) > 0.0001
            for name in ("scale", "scale_x", "scale_y")
        )
    ):
        filters.append(
            "scale="
            f"w='max(2\\,trunc(iw*({scale})*({scale_x})/2)*2)':"
            f"h='max(2\\,trunc(ih*({scale})*({scale_y})/2)*2)':flags=lanczos:eval=frame"
        )
    rotation, rotation_dynamic = _curve(
        clip,
        "transform.rotation",
        float(transform["rotation"]),
        duration,
        beat_projection=beat_projection,
    )
    if rotation_dynamic or abs(float(transform["rotation"])) > 0.0001:
        # FFmpeg rotw()/roth() take an angle in radians and ow/oh are
        # evaluated once at configuration. A static angle gets its exact even
        # bounding box; an animated angle gets the fixed even diagonal box,
        # which encloses every rotation without clipping.
        if rotation_dynamic:
            rotate_w = rotate_h = "ceil(hypot(iw\\,ih)/2)*2"
        else:
            rotate_angle = f"({rotation})*PI/180"
            rotate_w = f"max(2\\,ceil(rotw({rotate_angle})/2-0.000001)*2)"
            rotate_h = f"max(2\\,ceil(roth({rotate_angle})/2-0.000001)*2)"
        filters.append(
            f"rotate='({rotation})*PI/180':ow='{rotate_w}':oh='{rotate_h}':c=black@0"
        )
    opacity, opacity_dynamic = _curve(
        clip,
        "transform.opacity",
        float(transform["opacity"]),
        duration,
        beat_projection=beat_projection,
    )
    clip_opacity, clip_opacity_dynamic = _curve(
        clip,
        "opacity",
        _bounded(clip.get("track_opacity", clip.get("opacity", 1.0)), 1.0, 0.0, 1.0),
        duration,
        beat_projection=beat_projection,
    )
    if opacity_dynamic or clip_opacity_dynamic:
        # FFmpeg geq uses uppercase T; the other timeline filters use t.
        # Translate only the standalone compiler-owned time variable, as in
        # the donor renderer, so functions such as lt remain unchanged.
        alpha_expression = re.sub(r"(?<![A-Za-z_])t(?![A-Za-z_])", "T",
                                  f"({opacity})*({clip_opacity})")
        filters.extend(
            (
                "format=rgba",
                "geq="
                "r='r(X,Y)':g='g(X,Y)':b='b(X,Y)':"
                f"a='alpha(X,Y)*({alpha_expression})'",
            )
        )
    else:
        alpha = float(opacity) * float(clip_opacity)
        if alpha < 0.9999:
            filters.extend(("format=rgba", f"colorchannelmixer=aa={alpha:.6f}"))
    transformed_label = f"[{label_stem}t]"
    chains = [source + "," + ",".join(filters) + transformed_label]
    x_expr, _x_dynamic = _curve(
        clip,
        "transform.x",
        float(transform["x"]),
        duration,
        beat_projection=beat_projection,
    )
    y_expr, _y_dynamic = _curve(
        clip,
        "transform.y",
        float(transform["y"]),
        duration,
        beat_projection=beat_projection,
    )
    anchor_x, anchor_x_dynamic = _curve(
        clip, "transform.anchor_x", float(transform["anchor_x"]), duration
    )
    anchor_y, anchor_y_dynamic = _curve(
        clip, "transform.anchor_y", float(transform["anchor_y"]), duration
    )
    anchor_x_term = f"({anchor_x})" if anchor_x_dynamic else f"{float(transform['anchor_x']):.6f}"
    anchor_y_term = f"({anchor_y})" if anchor_y_dynamic else f"{float(transform['anchor_y']):.6f}"
    canvas_label = f"[{label_stem}c]"
    final_label = f"[{label_stem}]"
    chains.append(
        f"color=c=black@0:s={width}x{height}:r={fps:.6f}:d={duration:.6f},"
        f"format=rgba{canvas_label}"
    )
    chains.append(
        f"{canvas_label}{transformed_label}overlay="
        f"x='{width}*({x_expr})-overlay_w*{anchor_x_term}':"
        f"y='{height}*({y_expr})-overlay_h*{anchor_y_term}':"
        f"eval=frame:eof_action=pass:format=auto{final_label}"
    )
    return chains


def _audio_chain(
    clip: Mapping[str, Any],
    probe: VmeMediaProbe,
    *,
    input_index: int,
    duration: float,
    source_start: float,
    source_end: float,
    prepad_seconds: float,
    label: str,
    intro: tuple[str, float],
    outro: tuple[str, float],
) -> list[str]:
    chains: list[str] = []
    speed = _clip_speed(clip)
    if probe.has_audio:
        source_label = f"[{label}source]"
        tempo_part = ("," + _atempo_chain(speed)) if abs(speed - 1.0) > 1e-4 else ""
        source = (
            f"[{input_index}:a]atrim=start={source_start:.6f}:end={source_end:.6f},"
            f"asetpts=PTS-STARTPTS{tempo_part},aresample=48000,"
            f"aformat=sample_fmts=fltp:channel_layouts=stereo{source_label}"
        )
        chains.append(source)
        current = source_label
        if prepad_seconds > 0:
            silence_label = f"[{label}silence]"
            padded_label = f"[{label}padded]"
            chains.append(
                f"anullsrc=r=48000:cl=stereo:d={prepad_seconds:.6f}{silence_label}"
            )
            chains.append(
                f"{silence_label}{source_label}concat=n=2:v=0:a=1{padded_label}"
            )
            current = padded_label
        chain = f"{current}atrim=duration={duration:.6f},asetpts=PTS-STARTPTS"
    else:
        chain = f"anullsrc=r=48000:cl=stereo:d={duration:.6f}"
    muted = bool(clip.get("muted")) or bool(clip.get("track_muted"))
    volume = _bounded(clip.get("volume", 1.0), 1.0, 0.0, 4.0)
    track_volume = _bounded(clip.get("track_volume", 1.0), 1.0, 0.0, 4.0)
    gain = 0.0 if muted else min(8.0, volume * track_volume)
    if clip.get("normalize_audio") and probe.has_audio and not muted:
        target = _bounded(clip.get("normalize_target", -16.0), -16.0, -24.0, -8.0)
        chain += f",loudnorm=I={target:.2f}:TP=-1.5:LRA=11"
    if abs(gain - 1.0) > 0.0001:
        chain += f",volume={gain:.6f}"
    quality = str(clip.get("audio_quality", "neutral") or "neutral").lower()
    if quality == "voice":
        chain += ",highpass=f=80,lowpass=f=12000"
    elif quality == "music":
        chain += ",alimiter=limit=0.95:level=0"
    elif quality != "neutral":
        raise VmeFfmpegCompileError("clip audio_quality is unsupported")
    volume_points = clip.get("volume_keyframes", clip.get("volumeKeyframes"))
    if volume_points:
        if not isinstance(volume_points, list) or len(volume_points) > 64:
            raise VmeFfmpegCompileError("volume keyframes must be a bounded array")
        normalized = []
        for item in volume_points:
            if not isinstance(item, Mapping):
                raise VmeFfmpegCompileError("volume keyframe must be an object")
            raw_time = _number(item.get("time"), "volume keyframe time", 0.0, 86400.0)
            clamped_time = min(raw_time, duration)
            normalized.append(
                {
                    "time": clamped_time,
                    "value": _number(
                        item.get("value"), "volume keyframe value", 0.0, 4.0
                    ),
                }
            )
        normalized.sort(key=lambda item: item["time"])
        deduped: list[dict[str, float]] = []
        for point in normalized:
            if deduped and abs(deduped[-1]["time"] - point["time"]) <= 1e-6:
                deduped[-1] = point
            else:
                deduped.append(point)
        normalized = deduped
        if len(normalized) >= 2:
            expression = _volume_expression(normalized)
            chain += f",volume='{expression}':eval=frame"
    if intro[0] != "cut":
        chain += f",afade=t=in:st=0:d={intro[1]:.6f}"
    if outro[0] != "cut":
        chain += f",afade=t=out:st={max(0.0, duration - outro[1]):.6f}:d={outro[1]:.6f}"
    chains.append(chain + f"[{label}]")
    return chains


def _volume_expression(points: list[dict[str, float]]) -> str:
    expression = _fmt(points[-1]["value"])
    for index in range(len(points) - 2, -1, -1):
        left = points[index]
        right = points[index + 1]
        span = right["time"] - left["time"]
        segment = (
            _fmt(right["value"])
            if span <= 0.001
            else (
                f"({_fmt(left['value'])}+({_fmt(right['value'])}-{_fmt(left['value'])})"
                f"*(t-{_fmt(left['time'])})/{_fmt(span)})"
            )
        )
        expression = f"if(lt(t\\,{_fmt(right['time'])})\\,{segment}\\,{expression})"
    return expression


def _escape_filter_path_token(token: str) -> str:
    """Escape a path for use inside a single-quoted filtergraph option value.

    The value is parsed twice: once by the filtergraph parser and once by the
    option parser. Inside single quotes a backslash is literal, so an
    apostrophe becomes ``\\'\\''``: the backslash stays inside the quotes for
    the option parser, then the quote is closed, an escaped apostrophe is
    added and the quote is reopened.
    """

    return (
        token.replace("\\", "/")
        .replace(":", "\\:")
        .replace("'", "\\'\\''")
    )


def _text_chain(
    previous: str,
    output_label: str,
    clip: Mapping[str, Any],
    *,
    index: int,
    width: int,
    height: int,
    fps: float,
    start: float,
    duration: float,
    auxiliary_files: list[VmeAuxiliaryFile],
    font_paths: Mapping[str, str | Path],
    required_file_bindings: dict[str, str],
    beat_projection: ManualBeatClipProjection | None = None,
) -> str:
    style = clip.get("text_style")
    if not isinstance(style, Mapping):
        style = {}
    raw_text = str(clip.get("text", "") or "")
    max_chars = style.get("max_chars_per_line")
    if max_chars is not None:
        wrap_w = int(_bounded(max_chars, 48, 12, 120))
        raw_text = "\n".join(
            textwrap.fill(part, width=wrap_w) if part.strip() else ""
            for part in raw_text.splitlines()
        )
    content = raw_text.encode("utf-8")
    if not content or len(content) > MAX_VME_AUXILIARY_BYTES:
        raise VmeFfmpegCompileError("text clip content is empty or too large")
    token = f"AR_AUX_TEXT_{index:05d}"
    auxiliary_files.append(VmeAuxiliaryFile(token, f"text-{index:05d}.txt", content))
    family = str(style.get("font_family", "DejaVu Sans") or "DejaVu Sans")
    if _FONT_FAMILY.fullmatch(family) is None:
        raise VmeFfmpegCompileError("text font family contains unsupported characters")
    font_weight = str(style.get("font_weight", "normal") or "normal").lower()
    if font_weight not in {"normal", "bold"}:
        raise VmeFfmpegCompileError("text font_weight must be normal or bold")
    if font_weight == "bold" and "bold" not in family.casefold():
        family = f"{family} Bold"
    font_size = int(
        _bounded(style.get("font_size", max(28, height * 0.07)), 48, 12, 240)
    )
    color = str(style.get("color", "#ffffff") or "#ffffff")
    if _HEX_COLOR.fullmatch(color) is None:
        raise VmeFfmpegCompileError("text color must be a six-digit hex color")
    opacity, _ = _curve(
        clip,
        "text.opacity",
        1.0,
        duration,
        time_offset=start,
        beat_projection=beat_projection,
        timeline_time=True,
    )
    scale, _ = _curve(
        clip,
        "text.scale",
        1.0,
        duration,
        time_offset=start,
        beat_projection=beat_projection,
        timeline_time=True,
    )
    x_value, x_dynamic = _curve(clip, "text.x", 0.5, duration, time_offset=start)
    y_value, y_dynamic = _curve(clip, "text.y", 0.5, duration, time_offset=start)
    align = str(style.get("align", "center") or "center").lower()
    valign = str(style.get("valign", "middle") or "middle").lower()
    x = (
        f"w*({x_value})-text_w/2"
        if x_dynamic
        else {
            "left": "w*0.08",
            "right": "w-text_w-w*0.08",
        }.get(align, "(w-text_w)/2")
    )
    y = (
        f"h*({y_value})-text_h/2"
        if y_dynamic
        else {
            "top": "h*0.12",
            "bottom": "h-text_h-h*0.12",
        }.get(valign, "(h-text_h)/2")
    )
    rotation, has_rotation = _curve(
        clip, "text.rotation", 0.0, duration, time_offset=start
    )
    alpha = opacity
    intro = clip.get("intro")
    if isinstance(intro, Mapping) and str(intro.get("type", "cut")) != "cut":
        fade = min(duration, _bounded(intro.get("duration", 0.5), 0.5, 0.04, 5.0))
        alpha = f"({alpha})*min(1\\,max(0\\,(t-{start:.6f})/{fade:.6f}))"
    outro = clip.get("outro")
    if isinstance(outro, Mapping) and str(outro.get("type", "cut")) != "cut":
        fade = min(duration, _bounded(outro.get("duration", 0.5), 0.5, 0.04, 5.0))
        end = start + duration
        alpha = f"({alpha})*min(1\\,max(0\\,({end:.6f}-t)/{fade:.6f}))"
    font_path = next(
        (
            value
            for name, value in font_paths.items()
            if str(name).casefold() == family.casefold()
        ),
        font_paths.get("*"),
    )
    if font_path is None:
        font_option = f"font='{family}'"
    else:
        raw_font_path = str(font_path)
        if not raw_font_path or "\x00" in raw_font_path:
            raise VmeFfmpegCompileError("qualified font path is invalid")
        font_token = (
            "AR_FONT_" + hashlib.sha256(family.casefold().encode()).hexdigest()[:16]
        )
        prior = required_file_bindings.setdefault(font_token, raw_font_path)
        if prior != raw_font_path:
            raise VmeFfmpegCompileError("font token resolves to conflicting files")
        font_option = f"fontfile='{font_token}'"
    options = [
        font_option,
        f"textfile='{_escape_filter_path_token(token)}'",
        "expansion=none",
        f"fontcolor=0x{color[1:]}",
        f"fontsize='max(1\\,{font_size}*({scale}))'",
        f"x='{x}'",
        f"y='{y}'",
        f"alpha='{alpha}'",
        f"enable='between(t\\,{start:.6f}\\,{start + duration:.6f})'",
    ]
    if style.get("line_spacing") is not None:
        line_spacing = int(_bounded(style.get("line_spacing"), 8, 0, 48))
        options.append(f"line_spacing={line_spacing}")
    if bool(style.get("box", False)):
        box_color = str(style.get("box_color", "#000000") or "#000000")
        if _HEX_COLOR.fullmatch(box_color) is None:
            raise VmeFfmpegCompileError("text box color must be a six-digit hex color")
        box_opacity = _bounded(style.get("box_opacity", 0.35), 0.35, 0.0, 1.0)
        options.extend(("box=1", f"boxcolor=0x{box_color[1:]}@{box_opacity:.4f}"))
        if style.get("box_padding") is not None:
            box_pad = int(_bounded(style.get("box_padding"), 12, 0, 48))
            options.append(f"boxborderw={box_pad}")
    if bool(style.get("stroke", False)):
        stroke_color = str(style.get("stroke_color", "#000000") or "#000000")
        if _HEX_COLOR.fullmatch(stroke_color) is None:
            raise VmeFfmpegCompileError(
                "text stroke color must be a six-digit hex color"
            )
        stroke_width = int(_bounded(style.get("stroke_width", 2), 2, 1, 16))
        options.extend((f"borderw={stroke_width}", f"bordercolor=0x{stroke_color[1:]}"))
    if bool(style.get("shadow", False)):
        shadow_offset = int(_bounded(style.get("shadow_offset", 2), 2, 1, 12))
        shadow_opacity = _bounded(style.get("shadow_opacity", 0.55), 0.55, 0.0, 1.0)
        options.extend(
            (
                f"shadowcolor=0x000000@{shadow_opacity:.2f}",
                f"shadowx={shadow_offset}",
                f"shadowy={shadow_offset}",
            )
        )
    if not has_rotation:
        return f"{previous}drawtext=" + ":".join(options) + output_label
    layer = f"[textlayer{index}]"
    drawn = f"[textdraw{index}]"
    rotated = f"[textrot{index}]"
    return ";".join((
        f"color=c=black@0:s={width}x{height}:r={fps}:d={max(0.1, start + duration):.6f},"
        f"format=rgba{layer}",
        f"{layer}drawtext=" + ":".join(options) + drawn,
        f"{drawn}rotate='(({rotation})*PI/180)':ow=iw:oh=ih:c=black@0,"
        f"format=rgba{rotated}",
        f"{previous}{rotated}overlay=x=0:y=0:eof_action=pass:shortest=0:"
        f"repeatlast=0:format=auto{output_label}",
    ))


def _source_args(path: str, clip_type: str, duration: float, threads: int) -> list[str]:
    decoder = ["-threads", str(threads)]
    if clip_type == "image":
        return [*decoder, "-loop", "1", "-t", f"{duration + 0.25:.6f}", "-i", path]
    return [*decoder, "-i", path]


def _fade_transition(row: Mapping[str, Any], *, keyed: bool = False) -> str:
    duration = float(row["duration"])
    if row["type"] not in {"fadeblack", "fadewhite"}:
        return f"xfade=transition={row['xfade']}:duration={duration:.6f}:offset=0"
    if keyed:
        # These inputs are premultiplied GBRAP. Fade RGB through black/white
        # inside the evolving key mask; never cover lower layers with a solid
        # midpoint frame. P goes from outgoing (1) to incoming (0).
        alpha = "(a3(X,Y)*P+b3(X,Y)*(1-P))"
        color = "0" if row["type"] == "fadeblack" else alpha
        expression = (f"if(eq(PLANE,3),{alpha},"
                      f"if(gt(P,0.5),A*(2*P-1)+({color})*(2-2*P),"
                      f"({color})*(2*P)+B*(1-2*P)))")
        return f"xfade=transition=custom:duration={duration:.6f}:offset=0:expr='{expression}'"
    y_value = 16 if row["type"] == "fadeblack" else 235
    color_plane = f"if(eq(PLANE,0),{y_value},if(eq(PLANE,3),255,128))"
    expression = (
        f"if(gt(P,0.5),A*(2*P-1)+({color_plane})*(2-2*P),"
        f"({color_plane})*(2*P)+B*(1-2*P))"
    )
    return (
        f"xfade=transition=custom:duration={duration:.6f}:offset=0:expr='{expression}'"
    )


def vme_ffmpeg_compiler_capabilities() -> dict[str, Any]:
    """Return the content-safe, execution-free compiler support contract."""

    return {
        "schema_version": VME_FFMPEG_PLAN_SCHEMA_VERSION,
        "project_schema": "vme.project/1",
        "render_contract": "vme.render-contract/2",
        "transition_types": 22,
        "graphics_templates": list(GRAPHIC_TEMPLATES),
        "text_style_fields": [
            "align", "box", "box_color", "box_opacity", "box_padding",
            "color", "font_family", "font_size", "font_weight",
            "line_spacing", "max_chars_per_line", "shadow",
            "shadow_offset", "shadow_opacity", "stroke",
            "stroke_color", "stroke_width", "valign",
        ],
        "clip_speed_range": [0.25, 4.0],
        "focus_rect_supported": True,
        "audio_ducking_supported": True,
        "effect_types": sorted(_SUPPORTED_EFFECTS),
        "background": {
            "patterns": list(BACKGROUND_PATTERNS),
            "animations": list(BACKGROUND_ANIMATIONS),
            "keyframe_properties": list(BACKGROUND_CURVES),
            "opacity_range": [0, 1], "grain_range": [0, 1],
            "speed_range": [0.05, 2], "time_basis": "timeline_seconds",
            "maximum_points_per_curve": bridge_anim.MAX_KEYFRAME_POINTS,
        },
        "keyframe_properties": sorted(_SUPPORTED_KEYFRAMES),
        "effect_keyframes": {
            "properties": sorted(_ANIMATED_EFFECT_PROPERTIES),
            "maximum_groups_per_clip": bridge_anim.MAX_KEYFRAME_GROUPS,
            "maximum_points_per_curve": bridge_anim.MAX_KEYFRAME_POINTS,
            "easings": sorted(bridge_anim.KEYFRAME_EASINGS),
            "strength_range": [0.0, 2.0],
            "parameter_ranges": {
                name: [limits["min"], limits["max"]]
                for name in sorted(_ANIMATED_EFFECT_PROPERTIES)
                if (limits := bridge_anim.keyframe_target_defaults(name)) is not None
            },
            "time_basis": "clip_local_seconds",
            "repeated_instances_require_effect_id": True,
            "transition_preroll": "constant_local_zero_state",
            "transition_preroll_excluded_properties": ["strobe.rate"],
            "flash_animation_replaces_cyclic_pulse": True,
        },
        "visual_composition": [
            "absolute_timeline",
            "multi_track_layers",
            "contain_cover_stretch",
            "crop_position_scale_rotation_opacity",
            "six_blend_modes",
            "endpoint_fades",
        ],
        "audio_composition": [
            "trim_delay_gain_mute",
            "volume_keyframes",
            "endpoint_fades",
            "transition_acrossfade",
            "multi_track_mix_and_limit",
        ],
        "text_composition": [
            "managed_text_files",
            "qualified_font_file_binding",
            "position_scale_opacity_keyframes",
            "box_stroke_shadow",
        ],
        "manual_beat_reactors": {
            "source_modes": ["manual_bpm", "audio_clip", "audio_track"],
            "scopes": ["background", "clip", "project", "track"],
            "divisions": ["bar", "beat", "half", "two_beats"],
            "beat_filters": ["all", "bar", "downbeat", "strong"],
            "target_mix_modes": ["add", "multiply", "override"],
            "targets": sorted(MANUAL_BEAT_TARGETS),
            "background_targets": {
                "background.opacity": "brightness_contrast_pulse",
                "background.pattern_opacity": "brightness_saturation_pulse",
                "repeated_target_policy": "first_enabled_binding",
                "time_basis": "timeline_seconds",
                "source_scope": "timeline",
            },
            "target_fixed_controls": {
                "rgb_jitter.strength": {
                    "base": 0.0, "amount": 1.1, "min": 0.0, "max": 1.7,
                    "mix_mode": "override", "response_intensity": 1.0,
                    "max_bindings_per_target_clip": 1,
                },
            },
            "ordered_effect_targets": {
                name: {"mix_mode": "override", "response_intensity": [0.0, 2.0],
                       "independent_beat_enable_envelope": True,
                       "max_bindings_per_target_clip": MAX_MANUAL_BEAT_BINDINGS_PER_CLIP}
                for name in sorted(MANUAL_BEAT_ORDERED_EFFECT_TARGETS)
            },
            "presets": sorted(MANUAL_BEAT_PRESETS),
            "preset_fixed_controls": {
                "club_strobe": {"response_intensity": 1.0, "single_binding_effect_targets": ["rgb_jitter.strength"]},
                "drop_flash": {"response_intensity": [0.0, 2.0],
                               "independent_beat_enable_envelope": True},
            },
            "numeric_ranges": {
                "bpm": [20.0, 320.0],
                "source_offset_seconds": [-3600.0, 86400.0],
                "source_duration_seconds": [0.0, 86400.0],
                "phase_offset_seconds": [-8.0, 8.0],
                "attack_seconds": [0.001, 2.0],
                "release_seconds": [0.001, 5.0],
                "intensity": [0.0, 2.0],
            },
            "manual_bpm_fixed_controls": {
                "minimum_strength": 0.0,
                "randomness": 0.0,
                "smooth": 0.2,
            },
            "manual_bpm_response_windows_clamped_to_period": True,
            "analyzed_numeric_ranges": {"minimum_strength": [0.0, 1.0]},
            "analyzed_response_windows": "exact_attack_release_unclamped",
            "bounds": {
                "sources": MAX_MANUAL_BEAT_SOURCES,
                "reactors": MAX_MANUAL_BEAT_REACTORS,
                "targets_per_reactor": MAX_MANUAL_BEAT_TARGETS_PER_REACTOR,
                "reactors_per_clip": MAX_MANUAL_BEAT_REACTORS_PER_CLIP,
                "bindings_per_clip": MAX_MANUAL_BEAT_BINDINGS_PER_CLIP,
                "bindings": MAX_MANUAL_BEAT_BINDINGS,
                "reactor_fanout": MAX_MANUAL_BEAT_REACTOR_FANOUT,
                "expression_chars": MAX_MANUAL_BEAT_EXPRESSION_CHARS,
                "analyzed_events_per_target_clip": (
                    MAX_ANALYZED_BEAT_EVENTS_PER_CLIP
                ),
            },
            "analyzed_event_semantics": "exact_verified_cas_events",
            "analyzed_event_fallback": "none",
            "manual_only_divisions": ["half"],
            "analyzed_only_filters": ["strong"],
            "analyzed_source_placement": "timeline_only",
            "audio_track_requires_exactly_one_concrete_audio_clip": False,
            "audio_track_legacy_pair_requires_one_clip": True,
            "audio_track_combined_events": {
                "attachments": "exact_map_and_receipt_per_clip",
                "coverage": "every_concrete_clip_on_selected_audio_track",
                "maximum_attachments_per_project": 16,
                "empty_valid_track": "inactive",
                "combination": "clamped_sum_of_timeline_placed_event_envelopes",
                "analyzes_mixed_waveforms": False,
            },
            "generated_audio_equivalent": "registered_audio_clip_with_verified_analysis",
            "caller_expressions_accepted": False,
            "deterministic": True,
        },
        "requires_trusted_media_probes": True,
        "opens_only_timeline_referenced_media": True,
        "accepts_filesystem_paths_from_remote_callers": False,
        "accepts_ffmpeg_arguments": False,
        "accepts_filter_expressions": False,
        "cpu_encoder": "libx264",
        "gpu_required": False,
        "output_modes": {
            "acceleration": {
                "qualified": sorted(QUALIFIED_ACCELERATION_MODES),
                "auto_effective": "checked_gpu_or_cpu",
            },
            "scale_quality": {
                "qualified": sorted(QUALIFIED_SCALE_QUALITY_MODES),
                "auto_effective": "lanczos",
            },
            "fps_interpolation": {
                "qualified": sorted(QUALIFIED_FPS_INTERPOLATION_MODES),
                "auto_effective": "off",
            },
        },
        "executes_ffmpeg": False,
        "fail_closed_deferred": [
            "ai_scaling",
            "rife_fps_interpolation",
            "donor_generated_and_mix_source_enums_without_verified_semantics",
            "non_deterministic_beat_response_controls",
            "donor_effects_not_in_effect_types",
            "legacy_filesystem_subtitle_sidecars",
        ],
    }


def _render_ram_estimate(
    project, probes, input_artifact_ids, clips, durations, transitions, *,
    width, height, fps, threads, visual_layers, text_layers, beat_echo_instances,
) -> int:
    """Conservative admission estimate, not an enforced RSS ceiling.

    FFmpeg's transition fork consumes the end of an outgoing visual while its
    other branch still holds the prefix. Budget that entire decoded prefix;
    compressed file sizes and the count of encoder threads do not cover it.
    Repeated inputs have independent decoders even when their CAS ID is equal.
    """
    frame_bytes = ((width + 63) // 64) * 64 * height * 4
    by_artifact = {probe.artifact_id: probe for probe in probes.values()}
    decoder_bytes = 0
    for artifact_id in input_artifact_ids:
        probe = by_artifact[artifact_id]
        if probe.has_video:
            source_frame = ((probe.width + 63) // 64) * 64 * probe.height * 8
            decoder_bytes += (16 + threads) * source_frame
        if probe.has_audio:
            decoder_bytes += 8 * 1024**2
    transition_bytes = sum(
        math.ceil(max(0.0, durations[int(row["from_index"])] - float(row["duration"])) * fps)
        * frame_bytes
        for row in transitions
    )
    # Float stereo audio delayed to its timeline position is retained too.
    audio_delay_bytes = sum(
        math.ceil(_clip_start(clip) * 48_000) * 2 * 4
        for clip in clips if clip.get("type") in {"audio", "video"}
    )
    graph_bytes = (32 + 8 * visual_layers + 2 * text_layers) * frame_bytes
    temporal_bytes = vme_temporal_buffer_bytes(
        project, beat_echo_instances=beat_echo_instances, probes=probes,
    )
    return ((512 + max(0, threads - 1) * 64) * 1024**2 + decoder_bytes
            + graph_bytes + transition_bytes + audio_delay_bytes + temporal_bytes)


def compile_vme_ffmpeg_plan(
    project: Mapping[str, Any],
    *,
    source_paths: Mapping[str, str | Path],
    probes: Mapping[str, VmeMediaProbe | Mapping[str, Any]],
    output_path: str | Path,
    ffmpeg_executable: str = "ffmpeg",
    font_paths: Mapping[str, str | Path] | None = None,
    audio_beat_attachments: tuple[QualifiedAudioBeatAttachment, ...] = (),
    encoding: VideoEncoding | None = None,
) -> VmeFfmpegPlan:
    """Compile one validated AR VME project without executing FFmpeg."""

    if not isinstance(project, Mapping):
        raise TypeError("project must be an object")
    if not isinstance(audio_beat_attachments, tuple) or any(
        not isinstance(item, QualifiedAudioBeatAttachment)
        for item in audio_beat_attachments
    ):
        raise VmeFfmpegCompileError(
            "audio_beat_attachments must be a tuple of qualified values"
        )
    timeline = project.get("timeline")
    output = project.get("output")
    media_bin = project.get("media_bin")
    if not isinstance(timeline, Mapping) or not isinstance(output, Mapping):
        raise VmeFfmpegCompileError("project timeline and output must be objects")
    encoding_controls(output)
    if encoding is not None and not isinstance(encoding, VideoEncoding):
        raise VmeFfmpegCompileError("Encoding must be a host-qualified selection")
    if encoding is None and output.get("acceleration") == "gpu":
        raise VmeFfmpegCompileError("output.acceleration GPU requires a host-qualified encoder selection")
    encoding = encoding or VideoEncoding()
    if output.get("acceleration") == "cpu" and encoding.device_uuid is not None:
        raise VmeFfmpegCompileError("CPU output cannot use a GPU encoding selection")
    _output_fit_mode(output)
    output_modes = validate_render_output_modes(output)
    if not output_modes.qualified:
        raise VmeFfmpegCompileError(
            "render output modes are not qualified: " + "; ".join(output_modes.errors)
        )
    if (
        output_modes.effective_acceleration is None
        or output_modes.effective_scale_quality is None
        or output_modes.effective_fps_interpolation is None
    ):
        raise VmeFfmpegCompileError(
            "qualified render output modes have no effective CPU mapping"
        )
    qualified_output = dict(output)
    qualified_output.update(
        {
            "acceleration": output_modes.effective_acceleration,
            "scale_quality": output_modes.effective_scale_quality,
            "fps_interpolation": output_modes.effective_fps_interpolation,
        }
    )
    output = qualified_output
    if not isinstance(media_bin, list):
        raise VmeFfmpegCompileError("project media_bin must be an array")
    raw_clips = timeline.get("clips")
    if not isinstance(raw_clips, list) or not raw_clips:
        raise VmeFfmpegCompileError("timeline must contain at least one clip")
    clips = [
        copy.deepcopy(dict(item)) for item in raw_clips if isinstance(item, Mapping)
    ]
    if len(clips) != len(raw_clips):
        raise VmeFfmpegCompileError("timeline clips must be objects")
    # Layer volume/mute/solo/opacity/blend/effects/normalization (donor parity).
    apply_track_mix(timeline, clips)
    try:
        tts_sidecars = collect_vme_tts_sidecars(project)
    except ValueError as exc:
        raise VmeFfmpegCompileError(str(exc)) from exc
    _validate_features(project, clips)
    width = _integer(output.get("width"), "output width", 16, 16_384)
    height = _integer(output.get("height"), "output height", 16, 16_384)
    fps = _number(output.get("fps"), "output fps", 0.1, 240.0)
    raw_threads = output.get("threads", 1)
    # Project-v1 uses zero for automatic.  AR executes under a resource lease,
    # so the portable deterministic default is one explicit FFmpeg thread.
    threads = 1 if raw_threads == 0 else _integer(raw_threads, "output threads", 1, 32)
    output_path_text = str(output_path)
    ffmpeg_text = str(ffmpeg_executable)
    for field, value in (
        ("output path", output_path_text),
        ("FFmpeg executable", ffmpeg_text),
    ):
        if not value or "\x00" in value:
            raise VmeFfmpegCompileError(f"{field} is invalid")

    media_by_id: dict[str, dict[str, Any]] = {}
    for item in media_bin:
        if not isinstance(item, Mapping):
            raise VmeFfmpegCompileError("media_bin entries must be objects")
        media_id = str(item.get("media_id", "") or "")
        if not media_id or media_id in media_by_id:
            raise VmeFfmpegCompileError("media_bin identities must be unique")
        media_by_id[media_id] = dict(item)
    referenced_media_ids = referenced_vme_media_ids(project)
    missing_media_ids = [
        media_id for media_id in referenced_media_ids if media_id not in media_by_id
    ]
    if missing_media_ids:
        raise VmeFfmpegCompileError(
            f"timeline references unregistered media {missing_media_ids[0]}"
        )
    expected_media_ids = set(referenced_media_ids)
    if set(probes) != expected_media_ids:
        raise VmeFfmpegCompileError(
            "verified probes must exactly match timeline-referenced media"
        )
    if set(source_paths) != expected_media_ids:
        raise VmeFfmpegCompileError(
            "verified source paths must exactly match timeline-referenced media"
        )
    trusted_probes: dict[str, VmeMediaProbe] = {}
    private_paths: dict[str, str] = {}
    for media_id in referenced_media_ids:
        item = media_by_id[media_id]
        probe_value = probes.get(media_id)
        if probe_value is None:
            raise VmeFfmpegCompileError(
                f"verified probe is missing for media {media_id}"
            )
        probe = (
            probe_value
            if isinstance(probe_value, VmeMediaProbe)
            else VmeMediaProbe.from_mapping(probe_value)
        )
        if probe.artifact_id != item.get("artifact_id"):
            raise VmeFfmpegCompileError(f"probe identity differs for media {media_id}")
        path_value = source_paths.get(media_id)
        if path_value is None or not str(path_value) or "\x00" in str(path_value):
            raise VmeFfmpegCompileError(
                f"verified source path is missing for media {media_id}"
            )
        trusted_probes[media_id] = probe
        private_paths[media_id] = str(path_value)

    durations = [_clip_duration(clip) for clip in clips]
    starts = [_clip_start(clip) for clip in clips]
    try:
        beat_plan = compile_manual_beat_reactor_plan(
            timeline,
            clips,
            starts,
            durations,
            analyzed_attachments=audio_beat_attachments,
        )
    except ManualBeatReactorError as exc:
        raise VmeFfmpegCompileError(
            f"beat reactor plan is invalid: {exc}"
        ) from exc
    total = max(
        start + duration for start, duration in zip(starts, durations, strict=True)
    )
    raw_transition_pairs = timeline.get("transition_pairs")
    transition_plan = plan_transitions(
        list(beat_plan.transition_clips),
        transition_pairs=list(raw_transition_pairs) if raw_transition_pairs else None,
        legacy_transitions=list(timeline.get("transitions") or []),
        durations=durations,
        defer_unknown_durations=False,
    )
    if not transition_plan["ok"]:
        raise VmeFfmpegCompileError(
            "transition plan is invalid: " + "; ".join(transition_plan["errors"])
        )
    transitions = list(transition_plan["transitions"])
    outgoing = {
        int(row["from_index"]): (index, row) for index, row in enumerate(transitions)
    }
    first_visual = min(
        (
            index
            for index, clip in enumerate(clips)
            if clip.get("type") in {"video", "image"}
        ),
        key=lambda index: starts[index],
        default=None,
    )
    last_visual = max(
        (
            index
            for index, clip in enumerate(clips)
            if clip.get("type") in {"video", "image"}
        ),
        key=lambda index: starts[index] + durations[index],
        default=None,
    )
    if first_visual is None and not any(clip.get("type") == "text" for clip in clips):
        raise VmeFfmpegCompileError(
            "timeline requires at least one visual or text clip"
        )
    _validate_key_color_composition(
        clips,
        beat_projections=beat_plan.projections,
    )

    input_args: list[str] = []
    input_index: dict[int, int] = {}
    input_artifact_ids: list[str] = []
    for index, clip in enumerate(clips):
        if clip.get("type") == "text":
            continue
        media_id = str(clip.get("media_id", "") or "")
        media = media_by_id.get(media_id)
        if media is None:
            raise VmeFfmpegCompileError(
                f"clip {clip.get('id')} has no registered media"
            )
        probe = trusted_probes[media_id]
        clip_type = str(clip.get("type", "") or "")
        if clip_type in {"video", "image"} and not probe.has_video:
            raise VmeFfmpegCompileError(
                f"visual clip {clip.get('id')} has no video stream"
            )
        if clip_type == "audio" and not probe.has_audio:
            raise VmeFfmpegCompileError(
                f"audio clip {clip.get('id')} has no audio stream"
            )
        speed = _clip_speed(clip)
        source_end = _clip_in(clip) + durations[index] * speed
        if (
            clip_type != "image"
            and probe.duration_seconds is not None
            and source_end > probe.duration_seconds + 0.05
        ):
            raise VmeSourceDurationError(
                str(clip.get("id")), source_end, probe.duration_seconds
            )
        input_index[index] = len(input_artifact_ids)
        input_artifact_ids.append(str(media["artifact_id"]))
        input_args.extend(
            _source_args(private_paths[media_id], clip_type, durations[index], threads)
        )

    transition_input_index: dict[int, int] = {}
    for transition_index, row in enumerate(transitions):
        clip_index = int(row["to_index"])
        clip = clips[clip_index]
        media_id = str(clip["media_id"])
        transition_input_index[transition_index] = len(input_artifact_ids)
        input_artifact_ids.append(str(media_by_id[media_id]["artifact_id"]))
        input_args.extend(
            _source_args(
                private_paths[media_id], str(clip["type"]), float(row["duration"]), threads
            )
        )

    background = (
        timeline.get("background")
        if isinstance(timeline.get("background"), Mapping)
        else {}
    )
    background_values: dict[str, str] = {}
    for expression in beat_plan.background_expressions:
        background_values.setdefault(expression.property_name, expression.timeline_value_expression)
    try:
        background_source = compile_background_source(
            background, width=width, height=height, fps=fps, duration=total,
            beat_values=background_values,
        )
    except ValueError as exc:
        raise VmeFfmpegCompileError(str(exc)) from exc
    parts = [
        background_source,
        f"anullsrc=r=48000:cl=stereo:d={total:.6f}[abase]",
    ]
    visual_layers: list[dict[str, Any]] = []
    audio_labels = ["[abase]"]
    voice_audio_labels: list[str] = []
    music_audio_labels: list[str] = []
    neutral_audio_labels: list[str] = []
    audio_ducking = _normalize_audio_ducking(timeline)
    visual_count = 0
    audio_count = 0
    auxiliary_files: list[VmeAuxiliaryFile] = []
    required_file_bindings: dict[str, str] = {}
    font_paths = {} if font_paths is None else dict(font_paths)

    for index, clip in enumerate(clips):
        clip_type = str(clip.get("type", "") or "")
        if clip_type == "text":
            continue
        media_id = str(clip["media_id"])
        probe = trusted_probes[media_id]
        duration = durations[index]
        speed = _clip_speed(clip)
        source_start = _clip_in(clip)
        source_end = source_start + duration * speed
        intro = _endpoint(
            clip,
            "intro",
            timeline,
            global_endpoint=index == first_visual,
            duration=duration,
        )
        outro = _endpoint(
            clip,
            "outro",
            timeline,
            global_endpoint=index == last_visual,
            duration=duration,
        )
        if clip_type in {"video", "image"}:
            visual_count += 1
            parts.extend(
                _visual_chain(
                    clip,
                    input_index=input_index[index],
                    output=output,
                    width=width,
                    height=height,
                    fps=fps,
                    duration=duration,
                    source_start=source_start,
                    source_end=source_end,
                    prepad_seconds=0.0,
                    source_fps=probe.fps,
                    label_stem=f"vlayer{index}",
                    intro=intro,
                    outro=outro,
                    beat_projection=beat_plan.projection(index),
                )
            )
            transition = outgoing.get(index)
            if transition is None:
                parts.append(
                    f"[vlayer{index}]setpts=PTS+{starts[index]:.6f}/TB[v{index}]"
                )
                layer_end = starts[index] + duration
            else:
                transition_index, row = transition
                transition_duration = float(row["duration"])
                base_duration = duration - transition_duration
                parts.append(
                    f"[vlayer{index}]split=2[vbase{index}][vout{transition_index}]"
                )
                parts.append(
                    f"[vbase{index}]trim=duration={base_duration:.6f},"
                    f"setpts=PTS-STARTPTS+{starts[index]:.6f}/TB[v{index}]"
                )
                parts.append(
                    f"[vout{transition_index}]trim=start={base_duration:.6f}:end={duration:.6f},"
                    f"setpts=PTS-STARTPTS[vo{transition_index}]"
                )
                layer_end = starts[index] + base_duration
            blend = str(clip.get("blend_mode", "normal") or "normal").lower()
            if blend not in _BLEND_MODES:
                raise VmeFfmpegCompileError(
                    f"clip {clip.get('id')} blend mode is unsupported"
                )
            visual_layers.append(
                {
                    "label": f"[v{index}]",
                    "track": int(clip.get("track", 0)),
                    "start": starts[index],
                    "end": layer_end,
                    "blend": blend,
                    "sequence": index,
                }
            )
        parts.extend(
            _audio_chain(
                clip,
                probe,
                input_index=input_index[index],
                duration=duration,
                source_start=source_start,
                source_end=source_end,
                prepad_seconds=0.0,
                label=f"alayer{index}",
                intro=intro,
                outro=outro,
            )
        )
        audio_count += 1
        transition = outgoing.get(index)
        delay_ms = int(round(starts[index] * 1_000))
        if transition is None:
            parts.append(f"[alayer{index}]adelay={delay_ms}|{delay_ms}[a{index}]")
        else:
            transition_index, row = transition
            transition_duration = float(row["duration"])
            base_duration = duration - transition_duration
            parts.append(
                f"[alayer{index}]asplit=2[abase{index}][aout{transition_index}]"
            )
            parts.append(
                f"[abase{index}]atrim=duration={base_duration:.6f},asetpts=PTS-STARTPTS,"
                f"adelay={delay_ms}|{delay_ms}[a{index}]"
            )
            parts.append(
                f"[aout{transition_index}]atrim=start={base_duration:.6f}:end={duration:.6f},"
                f"asetpts=PTS-STARTPTS[ao{transition_index}]"
            )
        audio_labels.append(f"[a{index}]")
        clip_quality = str(clip.get("audio_quality", "neutral") or "neutral").lower()
        if clip_quality == "voice":
            voice_audio_labels.append(f"[a{index}]")
        elif clip_quality == "music":
            music_audio_labels.append(f"[a{index}]")
        else:
            neutral_audio_labels.append(f"[a{index}]")

    for transition_index, row in enumerate(transitions):
        incoming_index = int(row["to_index"])
        incoming = clips[incoming_index]
        media_id = str(incoming["media_id"])
        probe = trusted_probes[media_id]
        duration = float(row["duration"])
        speed = _clip_speed(incoming)
        source_in = _clip_in(incoming)
        needed_source = duration * speed
        actual_source_preroll = min(needed_source, source_in)
        actual_timeline_preroll = actual_source_preroll / speed
        prepad = max(0.0, duration - actual_timeline_preroll)
        source_start = source_in - actual_source_preroll
        source_end = source_in
        if actual_timeline_preroll <= 1.0 / max(1.0, fps):
            source_start = source_in
            min_source = max(0.05, 1.0 / fps) * speed
            if probe.duration_seconds is not None and probe.duration_seconds > source_in:
                min_source = min(min_source, probe.duration_seconds - source_in)
            source_end = source_in + min_source
            actual_timeline_preroll = min(duration, (source_end - source_start) / speed)
            prepad = max(0.0, duration - actual_timeline_preroll)
        frozen = _freeze_at_zero(incoming)
        parts.extend(
            _visual_chain(
                frozen,
                input_index=transition_input_index[transition_index],
                output=output,
                width=width,
                height=height,
                fps=fps,
                duration=duration,
                source_start=source_start,
                source_end=source_end,
                prepad_seconds=prepad,
                source_fps=probe.fps,
                label_stem=f"vin{transition_index}",
                intro=("cut", 0.0),
                outro=("cut", 0.0),
            )
        )
        outgoing_index = int(row["from_index"])
        outgoing_clip = clips[outgoing_index]
        keyed_transition = any(
            effect.get("enabled", True) is not False
            and str(effect.get("type", "") or "").lower() == "key_color"
            for clip in (outgoing_clip, incoming)
            for effect in [*(clip.get("track_effects") or []), *(clip.get("effects") or [])]
        )
        sources = f"[vo{transition_index}][vin{transition_index}]"
        after_fade = ""
        if keyed_transition:
            # Interpolate premultiplied RGB and alpha together. Straight RGB
            # interpolation would fade a disappearing subject twice (dark halo).
            parts.extend((
                f"[vo{transition_index}]format=gbrap,premultiply=inplace=1:planes=7[kout{transition_index}]",
                f"[vin{transition_index}]format=gbrap,premultiply=inplace=1:planes=7[kin{transition_index}]",
            ))
            sources = f"[kout{transition_index}][kin{transition_index}]"
            after_fade = "unpremultiply=inplace=1:planes=7,"
        parts.append(
            sources
            + f"{_fade_transition(row, keyed=keyed_transition)},{after_fade}format=yuva444p,"
            f"setpts=PTS+{float(row['start']):.6f}/TB[vx{transition_index}]"
        )
        visual_layers.append(
            {
                "label": f"[vx{transition_index}]",
                "track": int(row["track"]),
                "start": float(row["start"]),
                "end": float(row["boundary"]),
                "blend": str(
                    outgoing_clip.get("blend_mode", "normal") or "normal"
                ).lower(),
                "sequence": len(clips) + transition_index,
            }
        )
        parts.extend(
            _audio_chain(
                frozen,
                probe,
                input_index=transition_input_index[transition_index],
                duration=duration,
                source_start=source_start,
                source_end=source_end,
                prepad_seconds=prepad,
                label=f"ain{transition_index}",
                intro=("cut", 0.0),
                outro=("cut", 0.0),
            )
        )
        transition_delay = int(round(float(row["start"]) * 1_000))
        parts.append(
            f"[ao{transition_index}][ain{transition_index}]"
            f"acrossfade=d={duration:.6f}:c1=tri:c2=tri,"
            f"adelay={transition_delay}|{transition_delay}[ax{transition_index}]"
        )
        audio_labels.append(f"[ax{transition_index}]")
        tx_quality = str(outgoing_clip.get("audio_quality", "neutral") or "neutral").lower()
        if tx_quality == "voice":
            voice_audio_labels.append(f"[ax{transition_index}]")
        elif tx_quality == "music":
            music_audio_labels.append(f"[ax{transition_index}]")
        else:
            neutral_audio_labels.append(f"[ax{transition_index}]")

    previous = "[basev0]"
    stage = 0
    for layer in sorted(
        visual_layers,
        key=lambda item: (-item["track"], item["start"], item["sequence"]),
    ):
        stage += 1
        next_label = f"[basev{stage}]"
        enable = f"between(t,{layer['start']:.6f},{layer['end']:.6f})"
        if layer["blend"] == "normal":
            parts.append(
                f"{previous}{layer['label']}overlay=x=0:y=0:eof_action=pass:"
                f"enable='{enable}'{next_label}"
            )
        else:
            # Apply the foreground alpha after calculating the blend color.
            parts.extend((
                f"{previous}split=2[bgblend{stage}][bgoverlay{stage}]",
                f"{layer['label']}split=2[fgblend{stage}][fgmask{stage}]",
                f"[bgblend{stage}]format=gbrp[bgrgb{stage}]",
                f"[fgblend{stage}]format=gbrp[fgrgb{stage}]",
                f"[bgrgb{stage}][fgrgb{stage}]"
                f"blend=all_mode={layer['blend']}:all_opacity=1.000000:"
                f"shortest=0:repeatlast=0,format=rgb24[blended{stage}]",
                f"[fgmask{stage}]alphaextract[mask{stage}]",
                f"[blended{stage}][mask{stage}]alphamerge[masked{stage}]",
                f"[bgoverlay{stage}][masked{stage}]"
                f"overlay=x=0:y=0:eof_action=pass:enable='{enable}'{next_label}",
            ))
        previous = next_label

    text_count = 0
    text_indexes = sorted(
        (index for index, clip in enumerate(clips) if clip.get("type") == "text"),
        key=lambda index: (starts[index], index),
    )
    for index in text_indexes:
        text_count += 1
        stage += 1
        next_label = f"[basev{stage}]"
        parts.append(
            _text_chain(
                previous,
                next_label,
                clips[index],
                index=index,
                width=width,
                height=height,
                fps=fps,
                start=starts[index],
                duration=durations[index],
                auxiliary_files=auxiliary_files,
                font_paths=font_paths,
                required_file_bindings=required_file_bindings,
                beat_projection=beat_plan.projection(index),
            )
        )
        previous = next_label
    parts.append(f"{previous}format=yuv420p[vout]")
    if audio_ducking and voice_audio_labels and music_audio_labels:
        parts.append(f"anullsrc=r=48000:cl=stereo:d={total:.6f}[abase_v]")
        parts.append(f"anullsrc=r=48000:cl=stereo:d={total:.6f}[abase_m]")
        v_inputs = ["[abase_v]", *voice_audio_labels]
        m_inputs = ["[abase_m]", *music_audio_labels]
        parts.append(
            "".join(v_inputs)
            + f"amix=inputs={len(v_inputs)}:duration=longest:dropout_transition=0:normalize=0,"
            + f"atrim=start=0:end={total:.6f},asplit=2[avoice_mix][avoice_key]"
        )
        parts.append(
            "".join(m_inputs)
            + f"amix=inputs={len(m_inputs)}:duration=longest:dropout_transition=0:normalize=0,"
            + f"atrim=start=0:end={total:.6f}[amusic_sum]"
        )
        parts.append(
            "[amusic_sum][avoice_key]"
            f"sidechaincompress=threshold={audio_ducking['threshold']:.4f}:"
            f"ratio={audio_ducking['ratio']:.3f}:"
            f"attack={audio_ducking['attack_ms']:.2f}:"
            f"release={audio_ducking['release_ms']:.2f}:"
            f"makeup={audio_ducking['makeup']:.3f}[amusic_ducked]"
        )
        final_audio = ["[abase]", "[avoice_mix]", "[amusic_ducked]", *neutral_audio_labels]
        parts.append(
            "".join(final_audio)
            + f"amix=inputs={len(final_audio)}:duration=longest:dropout_transition=0:normalize=0,"
            + f"atrim=start=0:end={total:.6f},alimiter=limit=0.95:level=0,"
            + "aformat=sample_fmts=fltp:channel_layouts=stereo[aout]"
        )
    else:
        parts.append(
            "".join(audio_labels)
            + f"amix=inputs={len(audio_labels)}:duration=longest:dropout_transition=0:normalize=0,"
            + f"atrim=start=0:end={total:.6f},alimiter=limit=0.95:level=0,"
            + "aformat=sample_fmts=fltp:channel_layouts=stereo[aout]"
        )
    filter_complex = ";".join(parts)
    if len(filter_complex) > MAX_VME_FILTER_GRAPH_CHARS:
        raise VmeFfmpegCompileError(
            "compiled FFmpeg filter graph exceeds its byte limit"
        )
    arguments = (
        ffmpeg_text,
        "-hide_banner",
        "-nostdin",
        "-y",
        "-loglevel",
        "error",
        "-filter_threads",
        str(threads),
        "-filter_complex_threads",
        str(threads),
        *input_args,
        "-filter_complex",
        filter_complex,
        "-map",
        "[vout]",
        "-map",
        "[aout]",
        *encoding.arguments(),
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "aac",
        "-b:a",
        "192k",
        "-threads",
        str(threads),
        "-map_metadata",
        "-1",
        "-movflags",
        "+faststart",
        "-max_muxing_queue_size",
        "1024",
        output_path_text,
    )
    dependency_artifact_ids = list(dict.fromkeys(input_artifact_ids))
    dependency_seen = set(dependency_artifact_ids)
    for attachment in audio_beat_attachments:
        for artifact_id in (
            attachment.source_artifact_id,
            attachment.beat_map_artifact_id,
            attachment.processing_receipt_artifact_id,
        ):
            if artifact_id not in dependency_seen:
                dependency_seen.add(artifact_id)
                dependency_artifact_ids.append(artifact_id)
    for sidecar in tts_sidecars:
        if sidecar.artifact_id not in dependency_seen:
            dependency_seen.add(sidecar.artifact_id)
            dependency_artifact_ids.append(sidecar.artifact_id)
    if len(dependency_artifact_ids) > 256:
        raise VmeFfmpegCompileError(
            "compiled VME dependency artifact count exceeds its bound"
        )
    beat_echo_instances = sum(
        1 for clip, projection in zip(clips, beat_plan.projections, strict=True)
        if clip.get("type") not in {"audio", "text"}
        for expression in projection.expressions
        if expression.property_name == "echo_trails.strength" and expression.maximum > 0.001
    )
    estimated_ram_bytes = _render_ram_estimate(
        project, trusted_probes, input_artifact_ids, clips, durations, transitions,
        width=width, height=height, fps=fps, threads=threads,
        visual_layers=len(visual_layers), text_layers=text_count,
        beat_echo_instances=beat_echo_instances,
    )
    digest_document = {
        "schema_version": VME_FFMPEG_PLAN_SCHEMA_VERSION,
        "project_sha256": hashlib.sha256(_canonical(project)).hexdigest(),
        "filter_complex_sha256": hashlib.sha256(
            filter_complex.encode("utf-8")
        ).hexdigest(),
        "input_artifact_ids": input_artifact_ids,
        "dependency_artifact_ids": dependency_artifact_ids,
        "auxiliary_files": [
            {
                "token": item.token,
                "filename": item.filename,
                "sha256": hashlib.sha256(item.content).hexdigest(),
                "size_bytes": len(item.content),
            }
            for item in auxiliary_files
        ],
        "duration_seconds": round(total, 6),
        "encoding": encoding.as_dict(),
        "audio_encoder": "aac",
        "threads": threads,
        "thread_policy": "explicit-decoder-and-filter-pools-v1",
        "estimated_ram_bytes": estimated_ram_bytes,
    }
    return VmeFfmpegPlan(
        encoding=encoding,
        estimated_ram_bytes=estimated_ram_bytes,
        arguments=arguments,
        filter_complex=filter_complex,
        auxiliary_files=tuple(auxiliary_files),
        required_file_bindings=tuple(sorted(required_file_bindings.items())),
        input_artifact_ids=tuple(input_artifact_ids),
        dependency_artifact_ids=tuple(dependency_artifact_ids),
        duration_seconds=round(total, 6),
        transition_count=len(transitions),
        visual_layer_count=visual_count + len(transitions),
        audio_layer_count=audio_count + len(transitions),
        text_layer_count=text_count,
        manual_beat_source_count=beat_plan.source_count,
        manual_beat_reactor_count=beat_plan.reactor_count,
        manual_beat_enabled_reactor_count=beat_plan.enabled_reactor_count,
        manual_beat_applied_reactor_count=beat_plan.applied_reactor_count,
        manual_beat_target_binding_count=beat_plan.target_binding_count,
        analyzed_beat_source_count=beat_plan.analyzed_source_count,
        analyzed_beat_reactor_count=beat_plan.analyzed_reactor_count,
        analyzed_beat_enabled_reactor_count=(
            beat_plan.analyzed_enabled_reactor_count
        ),
        analyzed_beat_applied_reactor_count=(
            beat_plan.analyzed_applied_reactor_count
        ),
        analyzed_beat_target_binding_count=(
            beat_plan.analyzed_target_binding_count
        ),
        analyzed_beat_selected_event_count=(
            beat_plan.analyzed_selected_event_count
        ),
        beat_echo_instance_count=beat_echo_instances,
        plan_sha256=hashlib.sha256(_canonical(digest_document)).hexdigest(),
    )


__all__ = [
    "MAX_VME_AUXILIARY_BYTES",
    "MAX_VME_FILTER_GRAPH_CHARS",
    "VME_FFMPEG_PLAN_SCHEMA_VERSION",
    "VmeAuxiliaryFile",
    "VmeFfmpegCompileError",
    "VmeFfmpegPlan",
    "VmeMediaProbe",
    "compile_vme_ffmpeg_plan",
    "referenced_vme_media_ids",
    "vme_ffmpeg_compiler_capabilities",
]
