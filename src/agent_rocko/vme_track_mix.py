"""VME layer (track) mix settings: validation and render-time application.

Transferred from the Linux VME donor timeline (``web/src/timeline.js``
``TRACK_DEFAULT``/``getTrackMix``/``effectiveTrackMuted``/``effectiveTrackOpacity``
and the per-clip ``track_*`` render export). The donor's browser folded layer
settings into every clip before rendering; AR keeps the settings on the
project's track objects and folds them on the server at compile time, so every
render and preview path uses the same exact values.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, MutableMapping, Sequence
from typing import Any

TRACK_BLEND_MODES = frozenset({"normal", "multiply", "screen", "overlay", "darken", "lighten"})
TRACK_AUDIO_QUALITIES = frozenset({"neutral", "voice", "music"})
MAX_TRACK_NAME_CHARS = 120
MAX_TRACK_EFFECTS = 32
MAX_TRACK_BEAT_REACTORS = 8
_BOOLEAN_FIELDS = ("muted", "solo", "normalize", "locked", "collapsed")


def _number(value: Any, field: str, minimum: float, maximum: float) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError(f"{field} must be a finite number")
    if not minimum <= float(value) <= maximum:
        raise ValueError(f"{field} must be between {minimum:g} and {maximum:g}")
    return float(value)


def validate_track_mix(track: Mapping[str, Any], field: str) -> None:
    """Reject malformed optional layer settings; absent fields keep defaults."""

    name = track.get("name")
    if name is not None and (not isinstance(name, str) or len(name) > MAX_TRACK_NAME_CHARS):
        raise ValueError(f"{field}.name must be text of at most {MAX_TRACK_NAME_CHARS} characters")
    for key in _BOOLEAN_FIELDS:
        if key in track and not isinstance(track[key], bool):
            raise ValueError(f"{field}.{key} must be boolean")
    if "volume" in track:
        _number(track["volume"], f"{field}.volume", 0.0, 2.0)
    if "opacity" in track:
        _number(track["opacity"], f"{field}.opacity", 0.0, 1.0)
    if "normalize_target" in track:
        _number(track["normalize_target"], f"{field}.normalize_target", -24.0, -8.0)
    if "blend_mode" in track and track["blend_mode"] not in TRACK_BLEND_MODES:
        raise ValueError(f"{field}.blend_mode is unsupported")
    if "quality" in track and track["quality"] not in TRACK_AUDIO_QUALITIES:
        raise ValueError(f"{field}.quality is unsupported")
    for key, limit in (("effects", MAX_TRACK_EFFECTS), ("beat_reactors", MAX_TRACK_BEAT_REACTORS)):
        if key in track:
            value = track[key]
            if (
                isinstance(value, (str, bytes, bytearray))
                or not isinstance(value, Sequence)
                or len(value) > limit
                or any(not isinstance(item, Mapping) for item in value)
            ):
                raise ValueError(f"{field}.{key} must be at most {limit} objects")


def _clip_kind(clip: Mapping[str, Any]) -> str:
    kind = clip.get("type")
    return kind if kind in {"audio", "text"} else "video"


def apply_track_mix(timeline: Mapping[str, Any], clips: Sequence[MutableMapping[str, Any]]) -> None:
    """Fold each clip's effective layer settings into the clip (in place).

    Only settings actually present on the track object are applied, so older
    projects and clips that already carry donor ``track_*`` fields keep their
    values. Solo follows the donor: an audio solo silences every other audio
    layer and all embedded video audio; a visual solo hides other visual
    layers and silences their embedded audio.
    """

    tracks = {
        int(track["track"]): track
        for track in timeline.get("tracks") or ()
        if isinstance(track, Mapping) and isinstance(track.get("track"), int)
    }
    audio_solo = any(t.get("type") == "audio" and t.get("solo") is True for t in tracks.values())
    visual_solo = any(t.get("type") != "audio" and t.get("solo") is True for t in tracks.values())
    for clip in clips:
        track = tracks.get(clip.get("track")) if isinstance(clip.get("track"), int) else None
        if track is None:
            continue
        kind = _clip_kind(clip)
        solo = track.get("solo") is True
        is_audio_track = track.get("type") == "audio"
        muted = track["muted"] is True if "muted" in track else bool(clip.get("track_muted"))
        if audio_solo:
            muted = muted or not is_audio_track or not solo
        elif kind != "audio" and not is_audio_track and visual_solo and not solo:
            muted = True
        if "muted" in track or audio_solo or visual_solo:
            clip["track_muted"] = muted
        if "volume" in track:
            clip["track_volume"] = float(track["volume"])
        if kind != "audio":
            hidden = visual_solo and not solo and not is_audio_track
            if hidden:
                clip["track_opacity"] = 0.0
            elif "opacity" in track:
                clip["track_opacity"] = float(track["opacity"])
            if "blend_mode" in track:
                clip["blend_mode"] = str(track["blend_mode"])
        if "effects" in track:
            clip["track_effects"] = [dict(item) for item in track["effects"]]
        if "normalize" in track:
            clip["normalize_audio"] = track["normalize"] is True
        if "normalize_target" in track:
            clip["normalize_target"] = float(track["normalize_target"])
        if "quality" in track:
            clip["audio_quality"] = str(track["quality"])


def remap_track_references(value: Any, mapping: Mapping[int, int]) -> None:
    """Rewrite every beat-source ``audio_track`` reference through ``mapping``."""

    if isinstance(value, MutableMapping):
        sources = value.get("beat_sources")
        if isinstance(sources, list):
            for source in sources:
                _remap_source(source, mapping)
        for key, item in value.items():
            if key != "beat_sources":
                remap_track_references(item, mapping)
    elif isinstance(value, list):
        for item in value:
            remap_track_references(item, mapping)


def _remap_source(source: Any, mapping: Mapping[int, int]) -> None:
    if not isinstance(source, MutableMapping):
        return
    track = source.get("audio_track")
    if isinstance(track, int) and not isinstance(track, bool) and track in mapping:
        source["audio_track"] = mapping[track]
    for attachment in source.get("attachments") or ():
        if isinstance(attachment, MutableMapping):
            inner = attachment.get("audio_track")
            if isinstance(inner, int) and not isinstance(inner, bool) and inner in mapping:
                attachment["audio_track"] = mapping[inner]


__all__ = [
    "MAX_TRACK_BEAT_REACTORS",
    "MAX_TRACK_EFFECTS",
    "MAX_TRACK_NAME_CHARS",
    "TRACK_AUDIO_QUALITIES",
    "TRACK_BLEND_MODES",
    "apply_track_mix",
    "remap_track_references",
    "validate_track_mix",
]
