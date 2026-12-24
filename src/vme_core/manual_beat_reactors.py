"""Pure, bounded manual and artifact-backed beat-reactor compiler.

Only compiler-owned numeric inputs become FFmpeg expressions.  This module has
no process, cache, filesystem, network, or donor-runtime dependency.  It keeps
the small deterministic subset that Agent Rocko can represent exactly and
rejects the rest instead of silently weakening a saved project.
"""

from __future__ import annotations

import copy
import math
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from . import bridge_anim
from .audio_beat_attachments import (
    MAX_AUDIO_BEAT_ATTACHMENT_SOURCES,
    AudioBeatAttachmentError,
    QualifiedAudioBeatAttachment,
    validate_audio_track_beat_members,
)


MAX_MANUAL_BEAT_SOURCES = 16
MAX_MANUAL_BEAT_REACTORS = 64
MAX_MANUAL_BEAT_TARGETS_PER_REACTOR = 8
MAX_MANUAL_BEAT_REACTORS_PER_CLIP = 16
MAX_MANUAL_BEAT_BINDINGS_PER_CLIP = 32
MAX_MANUAL_BEAT_BINDINGS = 256
MAX_MANUAL_BEAT_REACTOR_FANOUT = 128
MAX_MANUAL_BEAT_EXPRESSION_CHARS = 4_096
MAX_ANALYZED_BEAT_EVENTS_PER_CLIP = 48

MANUAL_BEAT_EFFECT_TARGETS = frozenset(
    {
        "brightness_contrast.strength",
        "exposure.strength",
        "highlight_pop.strength",
        "hue_shift.strength",
        "light_flash.strength",
        "rgb_jitter.strength",
        "saturate.strength",
        "strobe.strength",
        "vignette.radius",
        "vignette.strength",
        "blur.strength",
        "grain.strength",
        "scanlines.line_opacity",
        "pixelate.strength",
        "glow.strength",
        "glitch.strength",
        "vhs_damage.strength",
        "camera_shake.strength",
        "camera_shake.amount",
        "camera_push_in.strength",
        "camera_push_in.amount",
        "camera_push_out.strength",
        "chromatic_aberration.strength",
        "chromatic_aberration.offset",
        "zoom_blur.strength",
        "echo_trails.strength",
    }
)

# These donor effects stack in reactor order and each has its own beat gate.
# Combining strengths first loses the gate or changes the composed pixels.
MANUAL_BEAT_ORDERED_EFFECT_TARGETS = frozenset({
    "light_flash.strength", "vignette.radius", "blur.strength", "grain.strength",
    "scanlines.line_opacity", "pixelate.strength", "glow.strength",
    "glitch.strength", "vhs_damage.strength",
    "camera_shake.strength", "camera_shake.amount",
    "camera_push_in.strength", "camera_push_in.amount", "camera_push_out.strength",
    "chromatic_aberration.strength", "chromatic_aberration.offset", "zoom_blur.strength",
    "echo_trails.strength",
})
MANUAL_BEAT_BACKGROUND_TARGETS = frozenset({"background.opacity", "background.pattern_opacity"})

MANUAL_BEAT_TARGETS = (
    frozenset(
        {
            "opacity",
            "text.opacity",
            "text.scale",
            "transform.opacity",
            "transform.rotation",
            "transform.scale",
            "transform.x",
            "transform.y",
        }
    )
    | MANUAL_BEAT_EFFECT_TARGETS
    | MANUAL_BEAT_BACKGROUND_TARGETS
)

# Exact deterministic subsets of the donor presets.  A donor preset containing
# even one unqualified effect/background target is not partially accepted.
MANUAL_BEAT_PRESETS: dict[str, tuple[dict[str, float | str], ...]] = {
    "focus_blur": (
        {"property": "blur.strength", "base": 0.0, "amount": 1.1, "min": 0.0, "max": 1.6},
        {"property": "hue_shift.strength", "base": 1.0, "amount": 0.22, "min": 0.0, "max": 2.0},
    ),
    "grain_kick": (
        {"property": "grain.strength", "base": 0.0, "amount": 1.15, "min": 0.0, "max": 1.8},
        {"property": "opacity", "base": 1.0, "amount": -0.18, "min": 0.2, "max": 1.0},
    ),
    "background_pulse": (
        {"property": "background.opacity", "base": 0.0, "amount": 0.65, "min": 0.0, "max": 1.0},
        {"property": "background.pattern_opacity", "base": 0.2, "amount": 0.45, "min": 0.0, "max": 1.0},
    ),
    "club_strobe": (
        {"property": "strobe.strength", "base": 0.0, "amount": 1.25, "min": 0.0, "max": 2.0},
        {"property": "saturate.strength", "base": 0.35, "amount": 0.65, "min": 0.0, "max": 2.0},
        {"property": "rgb_jitter.strength", "base": 0.0, "amount": 1.1, "min": 0.0, "max": 1.7},
    ),
    "drop_flash": (
        {"property": "light_flash.strength", "base": 0.0, "amount": 1.25, "min": 0.0, "max": 1.6},
        {"property": "vignette.radius", "base": 0.0, "amount": 1.05, "min": 0.0, "max": 2.0},
        {"property": "opacity", "base": 1.0, "amount": -0.18, "min": 0.35, "max": 1.0},
    ),
    "club_flash": (
        {
            "property": "strobe.strength",
            "base": 0.0,
            "amount": 1.15,
            "min": 0.0,
            "max": 2.0,
        },
        {
            "property": "saturate.strength",
            "base": 0.25,
            "amount": 0.55,
            "min": 0.0,
            "max": 2.0,
        },
    ),
    "bass_bounce": (
        {
            "property": "transform.scale",
            "base": 1.0,
            "amount": 0.16,
            "min": 0.8,
            "max": 1.35,
            "mix_mode": "multiply",
        },
        {
            "property": "transform.y",
            "base": 0.5,
            "amount": -0.055,
            "min": -2.0,
            "max": 3.0,
            "mix_mode": "add",
        },
    ),
    "snare_slide": (
        {
            "property": "transform.x",
            "base": 0.5,
            "amount": 0.12,
            "min": -2.0,
            "max": 3.0,
            "mix_mode": "add",
        },
        {
            "property": "transform.rotation",
            "base": 0.0,
            "amount": -3.5,
            "min": -45.0,
            "max": 45.0,
            "mix_mode": "add",
        },
    ),
    "wobble": (
        {
            "property": "transform.rotation",
            "base": 0.0,
            "amount": 7.0,
            "min": -45.0,
            "max": 45.0,
            "mix_mode": "add",
        },
        {
            "property": "transform.x",
            "base": 0.5,
            "amount": -0.045,
            "min": -2.0,
            "max": 3.0,
            "mix_mode": "add",
        },
    ),
    "offscreen_hit": (
        {
            "property": "transform.x",
            "base": 0.5,
            "amount": 0.55,
            "min": -2.0,
            "max": 3.0,
            "mix_mode": "add",
        },
        {
            "property": "transform.scale",
            "base": 1.0,
            "amount": 0.08,
            "min": 0.8,
            "max": 1.35,
            "mix_mode": "multiply",
        },
    ),
    "beat_fade": (
        {
            "property": "transform.opacity",
            "base": 1.0,
            "amount": -0.45,
            "min": 0.0,
            "max": 1.0,
            "mix_mode": "multiply",
        },
    ),
    "text_bounce": (
        {
            "property": "text.scale",
            "base": 1.0,
            "amount": 0.22,
            "min": 0.5,
            "max": 1.8,
            "mix_mode": "override",
        },
        {
            "property": "text.opacity",
            "base": 0.82,
            "amount": 0.18,
            "min": 0.0,
            "max": 1.0,
            "mix_mode": "override",
        },
    ),
    "soft_pulse": (
        {
            "property": "brightness_contrast.strength",
            "base": 1.0,
            "amount": 0.18,
            "min": 0.0,
            "max": 2.0,
        },
        {
            "property": "saturate.strength",
            "base": 0.12,
            "amount": 0.24,
            "min": 0.0,
            "max": 2.0,
        },
    ),
    "kick_flash": (
        {
            "property": "exposure.strength",
            "base": 1.0,
            "amount": 0.45,
            "min": 0.0,
            "max": 2.0,
        },
    ),
    "kick_punch_zoom": (
        {
            "property": "transform.scale",
            "base": 1.0,
            "amount": 0.24,
            "min": 0.9,
            "max": 1.55,
            "mix_mode": "multiply",
        },
        {
            "property": "brightness_contrast.strength",
            "base": 1.0,
            "amount": 0.18,
            "min": 0.0,
            "max": 2.0,
        },
    ),
    "studio_punch": (
        {
            "property": "transform.scale",
            "base": 1.0,
            "amount": 0.042,
            "min": 0.95,
            "max": 1.15,
            "mix_mode": "multiply",
        },
        {
            "property": "highlight_pop.strength",
            "base": 0.0,
            "amount": 0.55,
            "min": 0.0,
            "max": 1.5,
        },
    ),
    "neon_pop": (
        {
            "property": "highlight_pop.strength",
            "base": 0.0,
            "amount": 0.72,
            "min": 0.0,
            "max": 1.5,
        },
    ),
    "smooth_breathe": (
        {
            "property": "transform.scale",
            "base": 1.0,
            "amount": 0.028,
            "min": 0.96,
            "max": 1.10,
            "mix_mode": "multiply",
        },
        {
            "property": "highlight_pop.strength",
            "base": 0.0,
            "amount": 0.30,
            "min": 0.0,
            "max": 1.2,
        },
    ),
}

_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,95}$")
_SOURCE_FIELDS = frozenset(
    {
        "id",
        "mode",
        "audio_clip_id",
        "audio_track",
        "bpm",
        "offset",
        "time_signature",
        "duration",
        "analysis",
    }
)
_ANALYZED_SOURCE_COMMON_FIELDS = frozenset(
    {
        "id",
        "mode",
        "beat_map_artifact_id",
        "processing_receipt_artifact_id",
        "offset",
    }
)
_ANALYZED_CLIP_SOURCE_FIELDS = _ANALYZED_SOURCE_COMMON_FIELDS | {"audio_clip_id"}
_ANALYZED_TRACK_SOURCE_FIELDS = _ANALYZED_SOURCE_COMMON_FIELDS | {"audio_track"}
_ANALYSIS_FIELDS = frozenset(
    {"algorithm", "sensitivity", "min_interval", "frequency_focus"}
)
_REACTOR_FIELDS = frozenset(
    {
        "id",
        "enabled",
        "source_id",
        "scope",
        "mix_mode",
        "target_track",
        "target_clip_id",
        "preset",
        "triggers",
        "response",
        "targets",
    }
)
_TRIGGER_FIELDS = frozenset({"beat_filter", "division", "phase_offset", "min_strength"})
_RESPONSE_FIELDS = frozenset({"attack", "release", "smooth", "intensity", "randomness", "curve"})
_RESPONSE_CURVES = frozenset({"linear", "ease_out"})
_TARGET_FIELDS = frozenset({"property", "base", "amount", "min", "max", "mix_mode"})
_CANONICAL_FIXED_TARGET_CONTROLS = {
    "rgb_jitter.strength": (0.0, 1.1, 0.0, 1.7, "override"),
}
_FIXED_INTENSITY_TARGETS = frozenset(_CANONICAL_FIXED_TARGET_CONTROLS)


class ManualBeatReactorError(ValueError):
    """A beat configuration cannot be represented by the qualified subset."""


@dataclass(frozen=True, slots=True)
class ManualBeatSource:
    source_id: str
    bpm: float
    offset: float
    beats_per_bar: int
    duration: float

    def transition_dict(self) -> dict[str, Any]:
        return {
            "id": self.source_id,
            "mode": "manual_bpm",
            "bpm": self.bpm,
            "offset": self.offset,
            "time_signature": [self.beats_per_bar, 4],
            "duration": self.duration,
        }


@dataclass(frozen=True, slots=True)
class ManualBeatTarget:
    property_name: str
    base: float
    amount: float
    minimum: float
    maximum: float
    mix_mode: str

    def transition_dict(self) -> dict[str, Any]:
        return {
            "property": self.property_name,
            "base": self.base,
            "amount": self.amount,
            "min": self.minimum,
            "max": self.maximum,
            "mix_mode": self.mix_mode,
        }


@dataclass(frozen=True, slots=True)
class ManualBeatReactor:
    reactor_id: str
    enabled: bool
    source_id: str
    scope: str
    inheritance: str
    target_track: int
    target_clip_id: str
    division: str
    beat_filter: str
    minimum_strength: float
    phase_offset: float
    attack: float
    release: float
    intensity: float
    targets: tuple[ManualBeatTarget, ...]
    preset: str = ""
    curve: str = "linear"


@dataclass(frozen=True, slots=True)
class ManualBeatTargetExpression:
    property_name: str
    mix_mode: str
    local_value_expression: str
    timeline_value_expression: str
    local_delta_expression: str
    timeline_delta_expression: str
    minimum: float
    maximum: float
    reactor_id: str
    source_id: str
    local_enable_expression: str | None = None


@dataclass(frozen=True, slots=True)
class ManualBeatClipProjection:
    clip_id: str
    expressions: tuple[ManualBeatTargetExpression, ...]

    def combine(
        self,
        property_name: str,
        base_expression: str,
        *,
        timeline_time: bool,
    ) -> tuple[str, bool]:
        """Combine bounded compiler expressions in deterministic context order."""

        selected = tuple(
            item for item in self.expressions if item.property_name == property_name
        )
        if not selected:
            return base_expression, False
        expression = base_expression
        for item in selected:
            delta = (
                item.timeline_delta_expression
                if timeline_time
                else item.local_delta_expression
            )
            value = (
                item.timeline_value_expression
                if timeline_time
                else item.local_value_expression
            )
            if item.mix_mode == "add":
                expression = f"({expression})+({delta})"
            elif item.mix_mode == "multiply":
                expression = f"({expression})*(1+({delta}))"
            else:
                expression = value
        defaults = bridge_anim.beat_target_defaults(property_name)
        if defaults is None:
            raise ManualBeatReactorError(
                f"manual beat target {property_name!r} has no bounds"
            )
        lower = float(defaults["bound_min"])
        upper = float(defaults["bound_max"])
        expression = _clamp_expression(expression, lower, upper)
        if len(expression) > MAX_MANUAL_BEAT_EXPRESSION_CHARS:
            raise ManualBeatReactorError(
                f"manual beat expression for {property_name} exceeds its bound"
            )
        return expression, True


@dataclass(frozen=True, slots=True)
class ManualBeatReactorPlan:
    projections: tuple[ManualBeatClipProjection, ...]
    transition_clips: tuple[dict[str, Any], ...]
    source_count: int
    reactor_count: int
    enabled_reactor_count: int
    applied_reactor_count: int
    target_binding_count: int
    analyzed_source_count: int = 0
    analyzed_reactor_count: int = 0
    analyzed_enabled_reactor_count: int = 0
    analyzed_applied_reactor_count: int = 0
    analyzed_target_binding_count: int = 0
    analyzed_selected_event_count: int = 0
    background_expressions: tuple[ManualBeatTargetExpression, ...] = ()

    def projection(self, clip_index: int) -> ManualBeatClipProjection:
        return self.projections[clip_index]


@dataclass(frozen=True, slots=True)
class _AudioTrackBeatSource:
    source_id: str
    source_track: int
    offset: float
    members: tuple[QualifiedAudioBeatAttachment, ...]


BeatSource = ManualBeatSource | QualifiedAudioBeatAttachment | _AudioTrackBeatSource


@dataclass(frozen=True, slots=True)
class _Context:
    origin: str
    owner: int | str | None
    sources: tuple[BeatSource, ...]
    reactors: tuple[ManualBeatReactor, ...]


def _number(value: Any, field: str, minimum: float, maximum: float) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ManualBeatReactorError(f"{field} must be numeric")
    number = float(value)
    if not math.isfinite(number) or not minimum <= number <= maximum:
        raise ManualBeatReactorError(f"{field} is outside its supported range")
    return number


def _integer(value: Any, field: str, minimum: int, maximum: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ManualBeatReactorError(f"{field} must be an integer")
    if not minimum <= value <= maximum:
        raise ManualBeatReactorError(f"{field} is outside its supported range")
    return value


def _identifier(value: Any, field: str, *, optional: bool = False) -> str:
    if optional and (value is None or value == ""):
        return ""
    if not isinstance(value, str) or _ID.fullmatch(value) is None:
        raise ManualBeatReactorError(f"{field} must be a bounded opaque identifier")
    return value


def _object(value: Any, field: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise ManualBeatReactorError(f"{field} must be an object")
    return value


def _exact_fields(
    value: Mapping[str, Any], allowed: frozenset[str], field: str
) -> None:
    extras = sorted(set(value) - allowed)
    if extras:
        raise ManualBeatReactorError(
            f"{field} contains unsupported fields: {', '.join(extras)}"
        )


def _items(value: Mapping[str, Any], key: str, field: str) -> list[Mapping[str, Any]]:
    if key not in value:
        return []
    raw = value[key]
    if not isinstance(raw, list):
        raise ManualBeatReactorError(f"{field}.{key} must be an array")
    items: list[Mapping[str, Any]] = []
    for index, item in enumerate(raw):
        if not isinstance(item, Mapping):
            raise ManualBeatReactorError(f"{field}.{key}[{index}] must be an object")
        items.append(item)
    return items


def _manual_source(raw: Mapping[str, Any], field: str) -> ManualBeatSource:
    _exact_fields(raw, _SOURCE_FIELDS, field)
    source_id = _identifier(raw.get("id"), f"{field}.id")
    mode = str(raw.get("mode", "") or "").lower()
    if mode != "manual_bpm":
        raise ManualBeatReactorError(
            f"{field}.mode must be manual_bpm; audio/generated/mix sources are unavailable"
        )
    if raw.get("audio_clip_id") not in (None, ""):
        raise ManualBeatReactorError(
            f"{field}.audio_clip_id is not valid for manual_bpm"
        )
    if "audio_track" in raw:
        _integer(raw["audio_track"], f"{field}.audio_track", 0, 200)
    bpm = _number(raw.get("bpm"), f"{field}.bpm", 20.0, 320.0)
    offset = _number(raw.get("offset", 0.0), f"{field}.offset", -3_600.0, 86_400.0)
    duration = _number(raw.get("duration", 0.0), f"{field}.duration", 0.0, 86_400.0)
    time_signature = raw.get("time_signature", [4, 4])
    if not isinstance(time_signature, (list, tuple)) or len(time_signature) != 2:
        raise ManualBeatReactorError(
            f"{field}.time_signature must contain two integers"
        )
    beats_per_bar = _integer(time_signature[0], f"{field}.time_signature[0]", 1, 32)
    _integer(time_signature[1], f"{field}.time_signature[1]", 1, 32)
    if "analysis" in raw:
        analysis = _object(raw["analysis"], f"{field}.analysis")
        _exact_fields(analysis, _ANALYSIS_FIELDS, f"{field}.analysis")
        algorithm = str(analysis.get("algorithm", "manual_grid_v1") or "").lower()
        if algorithm != "manual_grid_v1":
            raise ManualBeatReactorError(
                f"{field}.analysis.algorithm must be manual_grid_v1"
            )
        if "sensitivity" in analysis:
            _number(analysis["sensitivity"], f"{field}.analysis.sensitivity", 0.0, 1.0)
        if "min_interval" in analysis:
            _number(
                analysis["min_interval"], f"{field}.analysis.min_interval", 0.05, 2.0
            )
        focus = str(analysis.get("frequency_focus", "full") or "").lower()
        if focus != "full":
            raise ManualBeatReactorError(
                f"{field}.analysis.frequency_focus is not used by manual_bpm"
            )
    return ManualBeatSource(source_id, bpm, offset, beats_per_bar, duration)


def _analyzed_attachment_map(
    value: tuple[QualifiedAudioBeatAttachment, ...]
    | Mapping[str, QualifiedAudioBeatAttachment]
    | None,
) -> dict[str, tuple[QualifiedAudioBeatAttachment, ...]]:
    if value is None:
        return {}
    if isinstance(value, Mapping):
        rows = list(value.items())
    elif isinstance(value, tuple):
        rows = []
        for item in value:
            if not isinstance(item, QualifiedAudioBeatAttachment):
                raise TypeError("analyzed_attachments contain an invalid value")
            rows.append((item.source_id, item))
    else:
        raise TypeError("analyzed_attachments must be a tuple, mapping, or null")
    if len(rows) > MAX_AUDIO_BEAT_ATTACHMENT_SOURCES:
        raise ManualBeatReactorError("analyzed beat attachment count exceeds its bound")
    result: dict[str, tuple[QualifiedAudioBeatAttachment, ...]] = {}
    for raw_key, attachment in rows:
        if not isinstance(attachment, QualifiedAudioBeatAttachment):
            raise TypeError("analyzed_attachments contain an invalid value")
        key = _identifier(raw_key, "analyzed attachment key")
        if key != attachment.source_id:
            raise ManualBeatReactorError(
                "analyzed attachment key differs from its source identity"
            )
        previous = result.get(key, ())
        if previous and (
            attachment.mode != "audio_track"
            or any(item.mode != "audio_track" or item.source_clip_id == attachment.source_clip_id for item in previous)
        ):
            raise ManualBeatReactorError(
                "analyzed attachment source identities must be unique"
            )
        result[key] = (*previous, attachment)
    return result


def _analyzed_source(
    raw: Mapping[str, Any],
    field: str,
    *,
    origin: str,
    timeline: Mapping[str, Any],
    attachments: Mapping[str, tuple[QualifiedAudioBeatAttachment, ...]],
    used: set[str],
) -> QualifiedAudioBeatAttachment | _AudioTrackBeatSource:
    mode = str(raw.get("mode", "") or "").lower()
    if mode in {"generated", "mix"}:
        raise ManualBeatReactorError(f"{field}.mode {mode} is not qualified")
    if mode not in {"audio_clip", "audio_track"}:
        raise ManualBeatReactorError(f"{field}.mode is unsupported")
    if origin != "timeline":
        raise ManualBeatReactorError(
            "analyzed beat sources are supported only at timeline level"
        )
    if mode == "audio_track" and "attachments" in raw:
        try:
            members = validate_audio_track_beat_members(raw, timeline)
        except AudioBeatAttachmentError as exc:
            raise ManualBeatReactorError(str(exc)) from exc
        source_id = _identifier(raw.get("id"), f"{field}.id")
        qualified = attachments.get(source_id, ())
        by_clip = {item.source_clip_id: item for item in qualified}
        if len(qualified) != len(members) or set(by_clip) != {item["audio_clip_id"] for item in members}:
            raise ManualBeatReactorError(f"{field} has no exact qualified track attachments")
        offset = float(raw.get("offset", 0))
        ordered: list[QualifiedAudioBeatAttachment] = []
        for member in members:
            item = by_clip[str(member["audio_clip_id"])]
            if (item.mode != mode or item.source_track != raw["audio_track"]
                or item.beat_map_artifact_id != member["beat_map_artifact_id"]
                or item.processing_receipt_artifact_id != member["processing_receipt_artifact_id"]
                or item.offset != offset):
                raise ManualBeatReactorError(f"{field} differs from its qualified track attachments")
            ordered.append(item)
        used.add(source_id)
        return _AudioTrackBeatSource(source_id, int(raw["audio_track"]), offset, tuple(ordered))
    allowed = (
        _ANALYZED_CLIP_SOURCE_FIELDS
        if mode == "audio_clip"
        else _ANALYZED_TRACK_SOURCE_FIELDS
    )
    required = allowed - {"offset"}
    observed = set(raw)
    missing = sorted(required - observed)
    extra = sorted(observed - allowed)
    if missing or extra:
        details = []
        if missing:
            details.append("missing " + ", ".join(missing))
        if extra:
            details.append("unsupported " + ", ".join(extra))
        raise ManualBeatReactorError(
            f"{field} fields differ: {'; '.join(details)}"
        )
    source_id = _identifier(raw.get("id"), f"{field}.id")
    qualified = attachments.get(source_id, ())
    if len(qualified) != 1:
        raise ManualBeatReactorError(
            f"{field} has no exact qualified artifact attachment"
        )
    attachment = qualified[0]
    offset = _number(raw.get("offset", 0.0), f"{field}.offset", -3_600.0, 86_400.0)
    if (
        raw.get("mode") != attachment.mode
        or raw.get("beat_map_artifact_id") != attachment.beat_map_artifact_id
        or raw.get("processing_receipt_artifact_id")
        != attachment.processing_receipt_artifact_id
        or offset != attachment.offset
    ):
        raise ManualBeatReactorError(
            f"{field} differs from its qualified artifact attachment"
        )
    if mode == "audio_clip":
        selector = _identifier(raw.get("audio_clip_id"), f"{field}.audio_clip_id")
        if selector != attachment.source_clip_id:
            raise ManualBeatReactorError(
                f"{field}.audio_clip_id differs from qualified source placement"
            )
    else:
        selector = _integer(raw.get("audio_track"), f"{field}.audio_track", 0, 200)
        if selector != attachment.source_track:
            raise ManualBeatReactorError(
                f"{field}.audio_track differs from qualified source placement"
            )
    used.add(source_id)
    return attachment


def _source(
    raw: Mapping[str, Any],
    field: str,
    *,
    origin: str,
    timeline: Mapping[str, Any],
    attachments: Mapping[str, tuple[QualifiedAudioBeatAttachment, ...]],
    used: set[str],
) -> BeatSource:
    mode = str(raw.get("mode", "") or "").lower()
    if mode == "manual_bpm":
        return _manual_source(raw, field)
    if any(key in raw for key in {"bpm", "duration", "time_signature", "analysis"}):
        raise ManualBeatReactorError(
            f"{field}.mode must be manual_bpm for manual-grid source fields"
        )
    return _analyzed_source(
        raw,
        field,
        origin=origin,
        timeline=timeline,
        attachments=attachments,
        used=used,
    )


def _target(raw: Mapping[str, Any], field: str) -> ManualBeatTarget:
    _exact_fields(raw, _TARGET_FIELDS, field)
    property_name = str(raw.get("property", "") or "").strip().lower()
    if property_name not in MANUAL_BEAT_TARGETS:
        raise ManualBeatReactorError(
            f"{field}.property is not a qualified transform/text/opacity/color-effect target"
        )
    defaults = bridge_anim.beat_target_defaults(property_name)
    if defaults is None:  # guarded by MANUAL_BEAT_TARGETS
        raise ManualBeatReactorError(f"{field}.property has no qualified bounds")
    bound_min = float(defaults["bound_min"])
    bound_max = float(defaults["bound_max"])
    base = _number(
        raw.get("base", defaults["base"]), f"{field}.base", bound_min, bound_max
    )
    span = max(abs(bound_min), abs(bound_max), 1.0)
    amount = _number(
        raw.get("amount", defaults["amount"]), f"{field}.amount", -span, span
    )
    minimum = _number(
        raw.get("min", defaults["min"]), f"{field}.min", bound_min, bound_max
    )
    maximum = _number(
        raw.get("max", defaults["max"]), f"{field}.max", bound_min, bound_max
    )
    if minimum > maximum:
        raise ManualBeatReactorError(f"{field}.min must not exceed max")
    mix_mode = str(
        raw.get("mix_mode", defaults.get("mix_mode", "override")) or ""
    ).lower()
    if mix_mode not in {"override", "add", "multiply"}:
        raise ManualBeatReactorError(f"{field}.mix_mode is unsupported")
    if property_name in MANUAL_BEAT_ORDERED_EFFECT_TARGETS and mix_mode != "override":
        raise ManualBeatReactorError(
            f"{field}.mix_mode must be override for independently stacked effects"
        )
    expected_controls = _CANONICAL_FIXED_TARGET_CONTROLS.get(property_name)
    if expected_controls is not None and (
        (base, amount, minimum, maximum, mix_mode) != expected_controls
    ):
        raise ManualBeatReactorError(
            f"{field} must use the qualified canonical {property_name} controls"
        )
    return ManualBeatTarget(property_name, base, amount, minimum, maximum, mix_mode)


def _reactor(raw: Mapping[str, Any], field: str, origin: str) -> ManualBeatReactor:
    _exact_fields(raw, _REACTOR_FIELDS, field)
    reactor_id = _identifier(raw.get("id"), f"{field}.id")
    enabled = raw.get("enabled", True)
    if not isinstance(enabled, bool):
        raise ManualBeatReactorError(f"{field}.enabled must be boolean")
    source_id = _identifier(raw.get("source_id"), f"{field}.source_id", optional=True)
    scope = str(raw.get("scope", "track") or "").lower()
    if scope not in {"project", "track", "clip", "background"}:
        raise ManualBeatReactorError(
            f"{field}.scope must be project, track, clip, or background"
        )
    inheritance = str(raw.get("mix_mode", "stack") or "").lower()
    if inheritance not in {"stack", "override_track"}:
        raise ManualBeatReactorError(f"{field}.mix_mode is unsupported")
    if inheritance == "override_track" and (origin != "clip" or scope != "clip"):
        raise ManualBeatReactorError(
            f"{field}.override_track is only valid on a clip-scoped clip reactor"
        )
    target_track = _integer(raw.get("target_track", 0), f"{field}.target_track", 0, 200)
    target_clip_id = _identifier(
        raw.get("target_clip_id"), f"{field}.target_clip_id", optional=True
    )

    preset = str(raw.get("preset", "") or "").strip().lower()
    raw_targets = raw.get("targets", [])
    if not isinstance(raw_targets, list):
        raise ManualBeatReactorError(f"{field}.targets must be an array")
    if len(raw_targets) > MAX_MANUAL_BEAT_TARGETS_PER_REACTOR:
        raise ManualBeatReactorError(f"{field}.targets exceeds its bound")
    if preset and raw_targets:
        raise ManualBeatReactorError(
            f"{field} cannot combine a preset with explicit targets"
        )
    if preset:
        preset_targets = MANUAL_BEAT_PRESETS.get(preset)
        if preset_targets is None:
            raise ManualBeatReactorError(
                f"{field}.preset is unknown or contains unqualified effect/background targets"
            )
        raw_targets = [dict(item) for item in preset_targets]
    if not raw_targets:
        raise ManualBeatReactorError(f"{field} requires a qualified preset or target")
    targets = tuple(
        _target(_object(item, f"{field}.targets[{index}]"), f"{field}.targets[{index}]")
        for index, item in enumerate(raw_targets)
    )
    background_targets = [target for target in targets if target.property_name in MANUAL_BEAT_BACKGROUND_TARGETS]
    if background_targets and (origin != "timeline" or scope not in {"background", "project"} or target_clip_id):
        raise ManualBeatReactorError(f"{field} background targets require timeline project/background scope without a clip selector")
    if scope == "background" and len(background_targets) != len(targets):
        raise ManualBeatReactorError(f"{field} background scope requires background targets only")

    triggers = _object(raw.get("triggers", {}), f"{field}.triggers")
    _exact_fields(triggers, _TRIGGER_FIELDS, f"{field}.triggers")
    beat_filter = str(triggers.get("beat_filter", "all") or "").lower()
    if beat_filter not in {"all", "strong", "downbeat", "bar"}:
        raise ManualBeatReactorError(f"{field}.triggers.beat_filter is unsupported")
    division = str(triggers.get("division", "beat") or "").lower()
    if division not in {"beat", "half", "two_beats", "bar"}:
        raise ManualBeatReactorError(f"{field}.triggers.division is unsupported")
    phase_offset = _number(
        triggers.get("phase_offset", 0.0),
        f"{field}.triggers.phase_offset",
        -8.0,
        8.0,
    )
    min_strength = _number(
        triggers.get("min_strength", 0.0),
        f"{field}.triggers.min_strength",
        0.0,
        1.0,
    )

    response = _object(raw.get("response", {}), f"{field}.response")
    _exact_fields(response, _RESPONSE_FIELDS, f"{field}.response")
    attack = _number(
        response.get("attack", 0.025), f"{field}.response.attack", 0.001, 2.0
    )
    release = _number(
        response.get("release", 0.18), f"{field}.response.release", 0.001, 5.0
    )
    smooth = _number(response.get("smooth", 0.2), f"{field}.response.smooth", 0.0, 1.0)
    if abs(smooth - 0.2) > 1e-9:
        raise ManualBeatReactorError(
            f"{field}.response.smooth is not represented by the manual envelope"
        )
    intensity = _number(
        response.get("intensity", 1.0), f"{field}.response.intensity", 0.0, 2.0
    )
    if any(
        target.property_name in _FIXED_INTENSITY_TARGETS for target in targets
    ) and intensity != 1.0:
        fixed_target = next(
            target.property_name
            for target in targets
            if target.property_name in _FIXED_INTENSITY_TARGETS
        )
        raise ManualBeatReactorError(
            f"{field}.response.intensity must be 1 for {fixed_target}"
        )
    randomness = _number(
        response.get("randomness", 0.0), f"{field}.response.randomness", 0.0, 1.0
    )
    if randomness != 0.0:
        raise ManualBeatReactorError(
            f"{field}.response.randomness is unavailable in deterministic compilation"
        )
    curve = str(response.get("curve", "linear") or "linear").strip().lower()
    if curve not in _RESPONSE_CURVES:
        raise ManualBeatReactorError(
            f"{field}.response.curve must be one of {sorted(_RESPONSE_CURVES)}"
        )
    return ManualBeatReactor(
        reactor_id,
        enabled,
        source_id,
        scope,
        inheritance,
        target_track,
        target_clip_id,
        division,
        beat_filter,
        min_strength,
        phase_offset,
        attack,
        release,
        intensity,
        targets,
        preset,
        curve,
    )


def _fmt(number: float) -> str:
    if abs(number) < 0.0000005:
        return "0"
    return f"{number:.6f}".rstrip("0").rstrip(".") or "0"


def _subtract_time(time_var: str, offset: float) -> str:
    if offset < 0:
        return f"({time_var}+{_fmt(abs(offset))})"
    return f"({time_var}-{_fmt(offset)})"


def _clamp_expression(expression: str, minimum: float, maximum: float) -> str:
    return f"min(max(({expression})\\,{_fmt(minimum)})\\,{_fmt(maximum)})"


def _period(source: ManualBeatSource, reactor: ManualBeatReactor) -> float:
    base = 60.0 / source.bpm
    if reactor.division == "half":
        period = base * 0.5
    elif reactor.division == "two_beats":
        period = base * 2.0
    elif reactor.division == "bar" or reactor.beat_filter in {"downbeat", "bar"}:
        period = base * source.beats_per_bar
    else:
        period = base
    return min(30.0, max(0.05, period))


def _envelope(
    source: ManualBeatSource,
    reactor: ManualBeatReactor,
    clip_start: float,
    *,
    timeline_time: bool,
) -> str:
    period = _period(source, reactor)
    attack_limit = max(0.001, period * 0.45)
    # The preserved manual-grid contract clamps response windows to the chosen
    # BPM period.  Keeping that deterministic normalization supports the full
    # qualified 20-320 BPM range without allowing overlapping pulses.
    attack = min(attack_limit, reactor.attack)
    release_limit = max(0.001, min(5.0, period - attack))
    release = min(release_limit, reactor.release)
    offset = source.offset + reactor.phase_offset
    time_var = (
        "t" if timeline_time or abs(clip_start) <= 1e-9 else f"(t+{_fmt(clip_start)})"
    )
    position = f"mod({_subtract_time(time_var, offset)}\\,{_fmt(period)})"
    if reactor.curve == "ease_out":
        rise_u = f"(({position})/{_fmt(attack)})"
        rise = f"({rise_u}*{rise_u}*(3-2*{rise_u}))"
        fall_rem = f"(1-(({position})-{_fmt(attack)})/{_fmt(release)})"
        fall = f"({fall_rem}*{fall_rem})"
    else:
        rise = f"({position})/{_fmt(attack)}"
        fall = f"1-(({position})-{_fmt(attack)})/{_fmt(release)}"
    envelope = (
        f"if(lt({time_var}\\,{_fmt(offset)})\\,0\\,"
        f"if(lt({position}\\,{_fmt(attack)})\\,{rise}\\,"
        f"if(lt({position}\\,{_fmt(attack + release)})"
        f"\\,{fall}\\,0)))"
    )
    if source.duration > 0:
        envelope = f"if(gt({time_var}\\,{_fmt(source.duration)})\\,0\\,{envelope})"
    if len(envelope) > MAX_MANUAL_BEAT_EXPRESSION_CHARS:
        raise ManualBeatReactorError(
            f"reactor {reactor.reactor_id} envelope exceeds its expression bound"
        )
    return envelope


def _source_kind(
    source: BeatSource,
) -> str:
    return "manual" if isinstance(source, ManualBeatSource) else "analyzed"


def _validate_reactor_source_contract(
    reactor: ManualBeatReactor,
    source_kind: str,
) -> None:
    if source_kind == "manual":
        if reactor.beat_filter == "strong":
            raise ManualBeatReactorError(
                f"reactor {reactor.reactor_id} strong filtering is unavailable for manual_bpm"
            )
        if reactor.minimum_strength != 0.0:
            raise ManualBeatReactorError(
                f"reactor {reactor.reactor_id} min_strength is unavailable for manual_bpm"
            )
        return
    if reactor.division == "half":
        raise ManualBeatReactorError(
            f"reactor {reactor.reactor_id} half division is unavailable for analyzed events"
        )


def _analyzed_event_allowed(event: Any, reactor: ManualBeatReactor) -> bool:
    if event.strength < reactor.minimum_strength:
        return False
    if reactor.beat_filter == "strong" and event.kind not in {"strong", "downbeat"}:
        return False
    if reactor.beat_filter in {"downbeat", "bar"} and event.kind != "downbeat":
        return False
    ordinal = (event.bar - 1) * 4 + event.beat - 1
    if reactor.division == "two_beats" and ordinal % 2:
        return False
    if reactor.division == "bar" and event.kind != "downbeat":
        return False
    return True


def _analyzed_envelopes(
    source: QualifiedAudioBeatAttachment | _AudioTrackBeatSource,
    reactor: ManualBeatReactor,
    clip_start: float,
    clip_duration: float,
) -> tuple[str | None, str | None, int]:
    clip_end = clip_start + clip_duration
    span = reactor.attack + reactor.release
    selected: list[tuple[float, float]] = []
    combined = isinstance(source, _AudioTrackBeatSource)
    members = source.members if combined else (source,)
    overlaps = False
    for member in members:
        alignment = member.offset + reactor.phase_offset
        playback_start = member.source_timeline_start + alignment
        playback_end = playback_start + (member.source_out_time - member.source_in_time)
        if clip_end <= playback_start or clip_start >= playback_end:
            continue
        overlaps = True
        for event in member.events:
            if not _analyzed_event_allowed(event, reactor):
                continue
            event_time = member.source_timeline_start + (event.time - member.source_in_time) + alignment
            if event_time >= clip_end or event_time + span <= clip_start:
                continue
            selected.append((event_time, event.strength))
            if len(selected) > MAX_ANALYZED_BEAT_EVENTS_PER_CLIP:
                raise ManualBeatReactorError(
                    f"reactor {reactor.reactor_id} analyzed event count exceeds its per-clip bound"
                )
    if not overlaps or (combined and not selected):
        return None, None, 0
    if not selected:
        raise ManualBeatReactorError(
            f"reactor {reactor.reactor_id} overlaps source playback but selects no analyzed events"
        )
    if combined:
        selected.sort()

    def expression(time_var: str) -> str:
        terms: list[str] = []
        for event_time, strength in selected:
            position = f"({time_var}-{_fmt(event_time)})"
            if reactor.curve == "ease_out":
                rise_u = f"(({position})/{_fmt(reactor.attack)})"
                rise = f"({rise_u}*{rise_u}*(3-2*{rise_u}))"
                fall_rem = f"(1-(({position})-{_fmt(reactor.attack)})/{_fmt(reactor.release)})"
                fall = f"({fall_rem}*{fall_rem})"
            else:
                rise = f"({position})/{_fmt(reactor.attack)}"
                fall = (
                    f"1-(({position})-{_fmt(reactor.attack)})/{_fmt(reactor.release)}"
                )
            pulse = (
                f"if(lt({position}\\,0)\\,0\\,"
                f"if(lt({position}\\,{_fmt(reactor.attack)})\\,{rise}\\,"
                f"if(lt({position}\\,{_fmt(span)})\\,{fall}\\,0)))"
            )
            if abs(strength - 1.0) > 1e-9:
                pulse = f"({_fmt(strength)})*({pulse})"
            terms.append(pulse)
        envelope = f"min(1\\,{'+'.join(f'({term})' for term in terms)})"
        if len(envelope) > MAX_MANUAL_BEAT_EXPRESSION_CHARS:
            raise ManualBeatReactorError(
                f"reactor {reactor.reactor_id} analyzed envelope exceeds its expression bound"
            )
        return envelope

    local_time = "t" if abs(clip_start) <= 1e-9 else f"(t+{_fmt(clip_start)})"
    return expression(local_time), expression("t"), len(selected)


def _source_transition_dict(
    source: BeatSource,
) -> dict[str, Any]:
    if isinstance(source, ManualBeatSource):
        return source.transition_dict()
    if isinstance(source, _AudioTrackBeatSource):
        return {"id": source.source_id, "mode": "audio_track", "audio_track": source.source_track,
                "offset": source.offset, "attachments": [
                    {"audio_clip_id": item.source_clip_id, "beat_map_artifact_id": item.beat_map_artifact_id,
                     "processing_receipt_artifact_id": item.processing_receipt_artifact_id}
                    for item in source.members]}
    result: dict[str, Any] = {
        "id": source.source_id,
        "mode": source.mode,
        "beat_map_artifact_id": source.beat_map_artifact_id,
        "processing_receipt_artifact_id": source.processing_receipt_artifact_id,
        "offset": source.offset,
    }
    if source.mode == "audio_clip":
        result["audio_clip_id"] = source.source_clip_id
    else:
        result["audio_track"] = source.source_track
    return result


def _applies(
    reactor: ManualBeatReactor,
    origin: str,
    owner: int | str | None,
    clip_id: str,
    clip_track: int,
) -> bool:
    if reactor.scope == "background":
        return False
    if origin == "track" and owner != clip_track:
        return False
    if origin == "clip" and owner != clip_id:
        return False
    if reactor.target_clip_id and reactor.target_clip_id != clip_id:
        return False
    if reactor.scope == "clip":
        if reactor.target_clip_id:
            return reactor.target_clip_id == clip_id
        return origin == "clip" and owner == clip_id
    if reactor.scope == "track":
        return reactor.target_track == clip_track
    return True


def _target_for_clip(
    target: ManualBeatTarget, clip_type: str
) -> ManualBeatTarget | None:
    if clip_type == "text":
        if target.property_name == "opacity":
            return ManualBeatTarget(
                "text.opacity",
                target.base,
                target.amount,
                target.minimum,
                target.maximum,
                target.mix_mode,
            )
        return target if target.property_name.startswith("text.") else None
    if clip_type in {"video", "image"}:
        if (
            target.property_name == "opacity"
            or target.property_name.startswith("transform.")
            or target.property_name in MANUAL_BEAT_EFFECT_TARGETS
        ):
            return target
    return None


def _target_expression(
    target: ManualBeatTarget, reactor: ManualBeatReactor, source: BeatSource,
    local_envelope: str, timeline_envelope: str,
) -> ManualBeatTargetExpression:
    delta = target.amount * reactor.intensity
    local_delta = f"({_fmt(delta)})*({local_envelope})"
    timeline_delta = f"({_fmt(delta)})*({timeline_envelope})"
    local_value = _clamp_expression(f"{_fmt(target.base)}+({local_delta})", target.minimum, target.maximum)
    timeline_value = _clamp_expression(f"{_fmt(target.base)}+({timeline_delta})", target.minimum, target.maximum)
    if any(len(expression) > MAX_MANUAL_BEAT_EXPRESSION_CHARS for expression in
           (local_delta, timeline_delta, local_value, timeline_value)):
        raise ManualBeatReactorError(f"reactor {reactor.reactor_id} expression exceeds its bound")
    return ManualBeatTargetExpression(
        target.property_name, target.mix_mode, local_value, timeline_value,
        local_delta, timeline_delta, target.minimum, target.maximum,
        reactor.reactor_id, source.source_id,
        local_envelope if (target.property_name == "rgb_jitter.strength"
                           or target.property_name in MANUAL_BEAT_ORDERED_EFFECT_TARGETS) else None,
    )


def _contexts(
    timeline: Mapping[str, Any],
    clips: list[dict[str, Any]],
    attachments: Mapping[str, tuple[QualifiedAudioBeatAttachment, ...]],
    used_attachments: set[str],
) -> tuple[_Context, ...]:
    contexts: list[_Context] = []
    source_total = 0
    reactor_total = 0
    background = timeline.get("background")
    if isinstance(background, Mapping) and any(
        key in background
        for key in (
            "beat_sources",
            "beat_reactors",
            "_beat_sources",
            "_background_beat_reactors",
        )
    ):
        raise ManualBeatReactorError(
            "timeline.background beat sources/reactors are not qualified"
        )

    def build(
        value: Mapping[str, Any], field: str, origin: str, owner: int | str | None
    ) -> None:
        nonlocal reactor_total, source_total
        raw_sources = _items(value, "beat_sources", field)
        raw_reactors = _items(value, "beat_reactors", field)
        source_total += len(raw_sources)
        reactor_total += len(raw_reactors)
        if source_total > MAX_MANUAL_BEAT_SOURCES:
            raise ManualBeatReactorError("beat source count exceeds its bound")
        if reactor_total > MAX_MANUAL_BEAT_REACTORS:
            raise ManualBeatReactorError("manual beat reactor count exceeds its bound")
        contexts.append(
            _Context(
                origin,
                owner,
                tuple(
                    _source(
                        item,
                        f"{field}.beat_sources[{index}]",
                        origin=origin,
                        timeline=timeline,
                        attachments=attachments,
                        used=used_attachments,
                    )
                    for index, item in enumerate(raw_sources)
                ),
                tuple(
                    _reactor(item, f"{field}.beat_reactors[{index}]", origin)
                    for index, item in enumerate(raw_reactors)
                ),
            )
        )

    build(timeline, "timeline", "timeline", None)
    raw_tracks = timeline.get("tracks")
    if not isinstance(raw_tracks, list):
        raise ManualBeatReactorError("timeline.tracks must be an array")
    seen_tracks: set[int] = set()
    for index, raw_track in enumerate(raw_tracks):
        track = _object(raw_track, f"timeline.tracks[{index}]")
        track_id = _integer(
            track.get("track"), f"timeline.tracks[{index}].track", 0, 200
        )
        if track_id in seen_tracks:
            raise ManualBeatReactorError("timeline track identities must be unique")
        seen_tracks.add(track_id)
        build(track, f"timeline.tracks[{index}]", "track", track_id)
    seen_clips: set[str] = set()
    for index, clip in enumerate(clips):
        for synthetic in ("timeline_beat_reactors", "track_beat_reactors"):
            if synthetic in clip:
                raise ManualBeatReactorError(
                    f"timeline.clips[{index}].{synthetic} is compiler-owned context"
                )
        clip_id = _identifier(clip.get("id"), f"timeline.clips[{index}].id")
        if clip_id in seen_clips:
            raise ManualBeatReactorError("timeline clip identities must be unique")
        seen_clips.add(clip_id)
        track_id = _integer(clip.get("track"), f"timeline.clips[{index}].track", 0, 200)
        if track_id not in seen_tracks:
            raise ManualBeatReactorError(
                f"timeline.clips[{index}].track does not identify a project track"
            )
        build(clip, f"timeline.clips[{index}]", "clip", clip_id)
    return tuple(contexts)


def _has_beat_fields(
    timeline: Mapping[str, Any], clips: Sequence[Mapping[str, Any]]
) -> bool:
    if "beat_sources" in timeline or "beat_reactors" in timeline:
        if timeline.get("beat_sources") or timeline.get("beat_reactors"):
            return True
        # Empty arrays are an explicitly valid no-op configuration.
        for key in ("beat_sources", "beat_reactors"):
            if key in timeline and not isinstance(timeline[key], list):
                return True
    tracks = timeline.get("tracks")
    if isinstance(tracks, list):
        for track in tracks:
            if isinstance(track, Mapping) and (
                "beat_sources" in track or "beat_reactors" in track
            ):
                if track.get("beat_sources") or track.get("beat_reactors"):
                    return True
                if any(
                    key in track and not isinstance(track[key], list)
                    for key in ("beat_sources", "beat_reactors")
                ):
                    return True
    background = timeline.get("background")
    if isinstance(background, Mapping) and any(
        key in background
        for key in (
            "beat_sources",
            "beat_reactors",
            "_beat_sources",
            "_background_beat_reactors",
        )
    ):
        return True
    return any(
        any(
            key in clip
            for key in (
                "beat_sources",
                "beat_reactors",
                "timeline_beat_reactors",
                "track_beat_reactors",
            )
        )
        for clip in clips
    )


def compile_manual_beat_reactor_plan(
    timeline: Mapping[str, Any],
    clips: Sequence[Mapping[str, Any]],
    clip_starts: Sequence[float],
    clip_durations: Sequence[float],
    *,
    analyzed_attachments: tuple[QualifiedAudioBeatAttachment, ...]
    | Mapping[str, QualifiedAudioBeatAttachment]
    | None = None,
) -> ManualBeatReactorPlan:
    """Compile deterministic manual or qualified analyzed beat context."""

    if not isinstance(timeline, Mapping):
        raise TypeError("timeline must be an object")
    attachment_map = _analyzed_attachment_map(analyzed_attachments)
    clip_copies = [copy.deepcopy(dict(clip)) for clip in clips]
    if not _has_beat_fields(timeline, clip_copies):
        if attachment_map:
            raise ManualBeatReactorError(
                "qualified analyzed attachments have no project source descriptor"
            )
        return ManualBeatReactorPlan(
            tuple(
                ManualBeatClipProjection(str(clip.get("id", "") or ""), ())
                for clip in clip_copies
            ),
            tuple(clip_copies),
            0,
            0,
            0,
            0,
            0,
        )
    if len(clip_copies) != len(clip_starts) or len(clip_copies) != len(clip_durations):
        raise ManualBeatReactorError(
            "clip timing facts must exactly match timeline clips"
        )
    starts = [
        _number(value, f"clip_starts[{index}]", 0.0, 86_400.0)
        for index, value in enumerate(clip_starts)
    ]
    for index, value in enumerate(clip_durations):
        _number(value, f"clip_durations[{index}]", 0.001, 86_400.0)

    used_attachments: set[str] = set()
    contexts = _contexts(timeline, clip_copies, attachment_map, used_attachments)
    unused_attachments = sorted(set(attachment_map) - used_attachments)
    if unused_attachments:
        raise ManualBeatReactorError(
            "qualified analyzed attachments have no exact project source: "
            + ", ".join(unused_attachments)
        )
    sources = [source for context in contexts for source in context.sources]
    reactors = [reactor for context in contexts for reactor in context.reactors]
    if len(sources) > MAX_MANUAL_BEAT_SOURCES:
        raise ManualBeatReactorError("beat source count exceeds its bound")
    if len(reactors) > MAX_MANUAL_BEAT_REACTORS:
        raise ManualBeatReactorError("manual beat reactor count exceeds its bound")
    source_ids = [source.source_id for source in sources]
    reactor_ids = [reactor.reactor_id for reactor in reactors]
    if len(source_ids) != len(set(source_ids)):
        raise ManualBeatReactorError(
            "manual beat source identities must be globally unique"
        )
    if len(reactor_ids) != len(set(reactor_ids)):
        raise ManualBeatReactorError(
            "manual beat reactor identities must be globally unique"
        )
    source_by_id = {source.source_id: source for source in sources}
    known_source_ids = set(source_by_id)
    known_clip_ids = {str(clip.get("id")) for clip in clip_copies}
    known_track_ids = {
        int(track.get("track"))
        for track in timeline.get("tracks", [])
        if isinstance(track, Mapping) and isinstance(track.get("track"), int)
    }
    for reactor in reactors:
        if reactor.source_id and reactor.source_id not in known_source_ids:
            raise ManualBeatReactorError(
                f"reactor {reactor.reactor_id} references an unknown source"
            )
        if reactor.target_clip_id and reactor.target_clip_id not in known_clip_ids:
            raise ManualBeatReactorError(
                f"reactor {reactor.reactor_id} references an unknown clip"
            )
        if reactor.scope == "track" and reactor.target_track not in known_track_ids:
            raise ManualBeatReactorError(
                f"reactor {reactor.reactor_id} references an unknown track"
            )

    source_kinds = {_source_kind(source) for source in sources}
    reactor_kinds: dict[str, str] = {}
    for reactor in reactors:
        if reactor.source_id:
            source = source_by_id[reactor.source_id]
            kind = _source_kind(source)
        elif len(source_kinds) == 1:
            kind = next(iter(source_kinds))
        else:
            raise ManualBeatReactorError(
                f"reactor {reactor.reactor_id} must select a source in a mixed beat project"
            )
        _validate_reactor_source_contract(reactor, kind)
        reactor_kinds[reactor.reactor_id] = kind

    manual_sources = [source for source in sources if isinstance(source, ManualBeatSource)]
    analyzed_sources = [
        source for source in sources if not isinstance(source, ManualBeatSource)
    ]
    manual_reactors = [
        reactor for reactor in reactors if reactor_kinds[reactor.reactor_id] == "manual"
    ]
    analyzed_reactors = [
        reactor
        for reactor in reactors
        if reactor_kinds[reactor.reactor_id] == "analyzed"
    ]

    projections: list[ManualBeatClipProjection] = []
    transition_clips: list[dict[str, Any]] = []
    applied_reactors: set[str] = set()
    inactive_track_reactors: set[str] = set()
    suppressed_reactors: set[str] = set()
    fanout = 0
    total_bindings = 0
    manual_bindings = 0
    analyzed_bindings = 0
    analyzed_selected_events = 0
    for index, clip in enumerate(clip_copies):
        clip_id = str(clip["id"])
        clip_track = int(clip["track"])
        clip_type = str(clip.get("type", "") or "").lower()
        available_contexts = [
            context
            for context in contexts
            if context.origin == "timeline"
            or (context.origin == "track" and context.owner == clip_track)
            or (context.origin == "clip" and context.owner == clip_id)
        ]
        available_sources = [
            source for context in available_contexts for source in context.sources
        ]
        source_map = {source.source_id: source for source in available_sources}
        clip_context = next(
            context
            for context in available_contexts
            if context.origin == "clip" and context.owner == clip_id
        )
        override_track = any(
            reactor.enabled
            and reactor.scope == "clip"
            and reactor.inheritance == "override_track"
            for reactor in clip_context.reactors
        )
        if override_track:
            suppressed_reactors.update(
                reactor.reactor_id
                for context in available_contexts
                if context.origin == "track"
                for reactor in context.reactors
                if reactor.enabled
            )
        candidate_contexts = [
            context
            for context in available_contexts
            if not (override_track and context.origin == "track")
        ]
        applicable: list[
            tuple[
                _Context,
                ManualBeatReactor,
                BeatSource,
                tuple[ManualBeatTarget, ...],
            ]
        ] = []
        for context in candidate_contexts:
            for reactor in context.reactors:
                if not reactor.enabled or not _applies(
                    reactor, context.origin, context.owner, clip_id, clip_track
                ):
                    continue
                clip_targets = tuple(
                    selected
                    for target in reactor.targets
                    if (selected := _target_for_clip(target, clip_type)) is not None
                )
                if not clip_targets:
                    continue
                if reactor.source_id:
                    source = source_map.get(reactor.source_id)
                    if source is None:
                        raise ManualBeatReactorError(
                            f"reactor {reactor.reactor_id} source is unavailable in clip {clip_id} context"
                        )
                elif len(available_sources) == 1:
                    source = available_sources[0]
                elif not available_sources:
                    raise ManualBeatReactorError(
                        f"reactor {reactor.reactor_id} has no source in clip {clip_id} context"
                    )
                else:
                    raise ManualBeatReactorError(
                        f"reactor {reactor.reactor_id} must select one of multiple sources"
                    )
                applicable.append((context, reactor, source, clip_targets))
        if len(applicable) > MAX_MANUAL_BEAT_REACTORS_PER_CLIP:
            raise ManualBeatReactorError(
                f"manual beat reactor fanout for clip {clip_id} exceeds its bound"
            )
        fanout += len(applicable)
        if fanout > MAX_MANUAL_BEAT_REACTOR_FANOUT:
            raise ManualBeatReactorError(
                "manual beat reactor fanout exceeds its global bound"
            )
        expressions: list[ManualBeatTargetExpression] = []
        transition_groups: dict[str, list[dict[str, Any]]] = {
            "timeline": [],
            "track": [],
            "clip": [],
        }
        for context, reactor, source, targets in applicable:
            if isinstance(source, ManualBeatSource):
                local_envelope = _envelope(
                    source, reactor, starts[index], timeline_time=False
                )
                timeline_envelope = _envelope(
                    source, reactor, starts[index], timeline_time=True
                )
                selected_event_count = 0
            else:
                (
                    local_envelope,
                    timeline_envelope,
                    selected_event_count,
                ) = _analyzed_envelopes(
                    source,
                    reactor,
                    starts[index],
                    float(clip_durations[index]),
                )
                if local_envelope is None or timeline_envelope is None:
                    if isinstance(source, _AudioTrackBeatSource):
                        inactive_track_reactors.add(reactor.reactor_id)
                    continue
                analyzed_selected_events += selected_event_count
            transition_groups[context.origin].append(
                {
                    "id": reactor.reactor_id,
                    "enabled": True,
                    "source_id": source.source_id,
                    "scope": reactor.scope,
                    "target_track": reactor.target_track,
                    "target_clip_id": reactor.target_clip_id,
                    "preset": "",
                    "targets": [target.transition_dict() for target in targets],
                }
            )
            applied_reactors.add(reactor.reactor_id)
            for target in targets:
                expressions.append(_target_expression(
                    target, reactor, source, local_envelope, timeline_envelope,
                ))
                if isinstance(source, ManualBeatSource):
                    manual_bindings += 1
                else:
                    analyzed_bindings += 1
        if len(expressions) > MAX_MANUAL_BEAT_BINDINGS_PER_CLIP:
            raise ManualBeatReactorError(
                f"manual beat target bindings for clip {clip_id} exceed their bound"
            )
        for property_name in sorted({
            item.property_name for item in expressions if item.local_enable_expression is not None
            and item.property_name not in MANUAL_BEAT_ORDERED_EFFECT_TARGETS
        }):
            if sum(item.property_name == property_name for item in expressions) > 1:
                raise ManualBeatReactorError(
                    f"{property_name} with an independent enable envelope for clip {clip_id} exceeds its one-binding bound"
                )
        total_bindings += len(expressions)
        if total_bindings > MAX_MANUAL_BEAT_BINDINGS:
            raise ManualBeatReactorError(
                "manual beat target bindings exceed their global bound"
            )
        projections.append(ManualBeatClipProjection(clip_id, tuple(expressions)))

        transition_clip = copy.deepcopy(clip)
        for key in (
            "beat_sources",
            "beat_reactors",
            "timeline_beat_reactors",
            "track_beat_reactors",
        ):
            transition_clip.pop(key, None)
        if expressions:
            transition_clip["beat_sources"] = [
                _source_transition_dict(source) for source in available_sources
            ]
            for origin, key in (
                ("timeline", "timeline_beat_reactors"),
                ("track", "track_beat_reactors"),
                ("clip", "beat_reactors"),
            ):
                if transition_groups[origin]:
                    transition_clip[key] = transition_groups[origin]
        transition_clips.append(transition_clip)

    # Background consumers use the timeline clock and first matching target,
    # independently of clip inheritance and transition pre-roll.
    background_expressions: list[ManualBeatTargetExpression] = []
    timeline_context = contexts[0]
    timeline_sources = {source.source_id: source for source in timeline_context.sources}
    background_reactors = [reactor for reactor in timeline_context.reactors
                           if reactor.enabled and any(target.property_name in MANUAL_BEAT_BACKGROUND_TARGETS
                                                      for target in reactor.targets)]
    if len(background_reactors) > MAX_MANUAL_BEAT_REACTORS_PER_CLIP:
        raise ManualBeatReactorError("background beat reactor count exceeds its bound")
    fanout += len(background_reactors)
    if fanout > MAX_MANUAL_BEAT_REACTOR_FANOUT:
        raise ManualBeatReactorError("manual beat reactor fanout exceeds its global bound")
    timeline_duration = max((start + float(duration) for start, duration in
                             zip(starts, clip_durations, strict=True)), default=0.0)
    for reactor in background_reactors:
        source = timeline_sources.get(reactor.source_id) if reactor.source_id else (
            next(iter(timeline_sources.values())) if len(timeline_sources) == 1 else None)
        if source is None:
            raise ManualBeatReactorError(f"reactor {reactor.reactor_id} must select one available timeline source for the background")
        if isinstance(source, ManualBeatSource):
            envelope = _envelope(source, reactor, 0.0, timeline_time=True)
        else:
            _, envelope, selected_count = _analyzed_envelopes(source, reactor, 0.0, timeline_duration)
            if envelope is None:
                if isinstance(source, _AudioTrackBeatSource):
                    inactive_track_reactors.add(reactor.reactor_id)
                continue
            analyzed_selected_events += selected_count
        applied_reactors.add(reactor.reactor_id)
        for target in reactor.targets:
            if target.property_name not in MANUAL_BEAT_BACKGROUND_TARGETS:
                continue
            background_expressions.append(_target_expression(target, reactor, source, envelope, envelope))
            if isinstance(source, ManualBeatSource):
                manual_bindings += 1
            else:
                analyzed_bindings += 1
    if len(background_expressions) > MAX_MANUAL_BEAT_BINDINGS_PER_CLIP:
        raise ManualBeatReactorError("background beat target bindings exceed their bound")
    if total_bindings + len(background_expressions) > MAX_MANUAL_BEAT_BINDINGS:
        raise ManualBeatReactorError("manual beat target bindings exceed their global bound")

    enabled_reactors = {reactor.reactor_id for reactor in reactors if reactor.enabled}
    unapplied = sorted(enabled_reactors - applied_reactors - suppressed_reactors - inactive_track_reactors)
    if unapplied:
        raise ManualBeatReactorError(
            "enabled beat reactors have no qualified target or analyzed event: "
            + ", ".join(unapplied)
        )
    manual_reactor_ids = {reactor.reactor_id for reactor in manual_reactors}
    analyzed_reactor_ids = {reactor.reactor_id for reactor in analyzed_reactors}
    return ManualBeatReactorPlan(
        tuple(projections),
        tuple(transition_clips),
        len(manual_sources),
        len(manual_reactors),
        len(enabled_reactors & manual_reactor_ids),
        len(applied_reactors & manual_reactor_ids),
        manual_bindings,
        analyzed_source_count=len(analyzed_sources),
        analyzed_reactor_count=len(analyzed_reactors),
        analyzed_enabled_reactor_count=len(enabled_reactors & analyzed_reactor_ids),
        analyzed_applied_reactor_count=len(applied_reactors & analyzed_reactor_ids),
        analyzed_target_binding_count=analyzed_bindings,
        analyzed_selected_event_count=analyzed_selected_events,
        background_expressions=tuple(background_expressions),
    )


__all__ = [
    "MANUAL_BEAT_BACKGROUND_TARGETS",
    "MANUAL_BEAT_EFFECT_TARGETS",
    "MANUAL_BEAT_PRESETS",
    "MANUAL_BEAT_TARGETS",
    "MAX_ANALYZED_BEAT_EVENTS_PER_CLIP",
    "MAX_MANUAL_BEAT_BINDINGS",
    "MAX_MANUAL_BEAT_BINDINGS_PER_CLIP",
    "MAX_MANUAL_BEAT_EXPRESSION_CHARS",
    "MAX_MANUAL_BEAT_REACTOR_FANOUT",
    "MAX_MANUAL_BEAT_REACTORS",
    "MAX_MANUAL_BEAT_REACTORS_PER_CLIP",
    "MAX_MANUAL_BEAT_SOURCES",
    "MAX_MANUAL_BEAT_TARGETS_PER_REACTOR",
    "ManualBeatClipProjection",
    "ManualBeatReactorError",
    "ManualBeatReactorPlan",
    "ManualBeatTargetExpression",
    "compile_manual_beat_reactor_plan",
]
