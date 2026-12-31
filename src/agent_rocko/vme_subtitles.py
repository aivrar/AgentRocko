"""Bounded subtitle import primitives for Agent Rocko's VME timeline.

The Linux product stores subtitles as ordinary typed text clips.  This keeps
rendering inside the existing AR-owned FFmpeg compiler and avoids filesystem
sidecars, donor paths, or a second subtitle runtime.
"""

from __future__ import annotations

import math
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any


MAX_VME_SUBTITLE_CUES = 2_000
MAX_VME_SUBTITLE_SOURCE_BYTES = 2 * 1024 * 1024
MAX_VME_SUBTITLE_TEXT_CHARS = 4_000
MAX_VME_SUBTITLE_TIME_SECONDS = 24 * 60 * 60

_SRT_TIMESTAMP = re.compile(
    r"^\s*(\d{1,3}):([0-5]\d):([0-5]\d)[,.](\d{1,9})\s*-->\s*"
    r"(\d{1,3}):([0-5]\d):([0-5]\d)[,.](\d{1,9})(?:\s+.*)?$"
)
_FONT_FAMILY = re.compile(r"^[A-Za-z0-9 ._-]{1,80}$")
_HEX_COLOR = re.compile(r"^#[0-9A-Fa-f]{6}$")

_STYLE_FIELDS = frozenset(
    {
        "font_family",
        "font_size",
        "font_weight",
        "color",
        "box",
        "box_color",
        "box_opacity",
        "box_padding",
        "align",
        "valign",
        "line_spacing",
        "max_chars_per_line",
        "stroke",
        "stroke_color",
        "stroke_width",
        "shadow",
        "shadow_offset",
        "shadow_opacity",
    }
)
_CLIP_FIELDS = frozenset(
    {
        "id",
        "type",
        "track",
        "timeline_start",
        "duration",
        "text",
        "text_style",
        "source",
        "subtitle_index",
    }
)


class VmeSubtitleError(ValueError):
    """A subtitle payload cannot be represented safely on the VME timeline."""


@dataclass(frozen=True, slots=True)
class VmeSubtitleCue:
    start_seconds: float
    end_seconds: float
    text: str

    @property
    def duration_seconds(self) -> float:
        return self.end_seconds - self.start_seconds


def _number(value: Any, field: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise VmeSubtitleError(f"{field} must be a finite number")
    try:
        result = float(value)
    except OverflowError as exc:
        raise VmeSubtitleError(f"{field} must be a finite number") from exc
    if not math.isfinite(result):
        raise VmeSubtitleError(f"{field} must be a finite number")
    return result


def _cue(start: Any, end: Any, text: Any, *, field: str) -> VmeSubtitleCue:
    start_seconds = _number(start, f"{field}.start")
    end_seconds = _number(end, f"{field}.end")
    if not 0 <= start_seconds <= MAX_VME_SUBTITLE_TIME_SECONDS:
        raise VmeSubtitleError(f"{field}.start is outside the 24-hour timeline")
    if not 0 < end_seconds <= MAX_VME_SUBTITLE_TIME_SECONDS:
        raise VmeSubtitleError(f"{field}.end is outside the 24-hour timeline")
    if end_seconds - start_seconds < 0.001:
        raise VmeSubtitleError(f"{field}.end must be at least 1 ms after start")
    if not isinstance(text, str):
        raise VmeSubtitleError(f"{field}.text must be text")
    normalized_text = " ".join(part.strip() for part in text.splitlines()).strip()
    if not normalized_text or len(normalized_text) > MAX_VME_SUBTITLE_TEXT_CHARS:
        raise VmeSubtitleError(
            f"{field}.text must contain 1 to {MAX_VME_SUBTITLE_TEXT_CHARS} characters"
        )
    return VmeSubtitleCue(start_seconds, end_seconds, normalized_text)


def normalize_subtitle_cues(value: Any) -> tuple[VmeSubtitleCue, ...]:
    """Validate an explicit cue array without silently dropping entries."""

    if (
        isinstance(value, (str, bytes, bytearray))
        or not isinstance(value, Sequence)
        or not 1 <= len(value) <= MAX_VME_SUBTITLE_CUES
    ):
        raise VmeSubtitleError(
            f"cues must contain 1 to {MAX_VME_SUBTITLE_CUES} cue objects"
        )
    cues: list[VmeSubtitleCue] = []
    for index, raw in enumerate(value):
        if not isinstance(raw, Mapping) or set(raw) != {"start", "end", "text"}:
            raise VmeSubtitleError(
                f"cues[{index}] must contain only start, end, and text"
            )
        cues.append(_cue(raw["start"], raw["end"], raw["text"], field=f"cues[{index}]"))
    return tuple(cues)


def _timestamp_seconds(parts: tuple[str, str, str, str]) -> float:
    hours, minutes, seconds, fraction = parts
    return (
        int(hours) * 3600
        + int(minutes) * 60
        + int(seconds)
        + int(fraction) / (10 ** len(fraction))
    )


def parse_srt_subtitles(value: Any) -> tuple[VmeSubtitleCue, ...]:
    """Parse bounded SRT text, rejecting malformed blocks instead of losing cues."""

    if not isinstance(value, str):
        raise VmeSubtitleError("srt_text must be text")
    source = value.lstrip("\ufeff")
    try:
        source_bytes = source.encode("utf-8")
    except UnicodeError as exc:  # pragma: no cover - Python strings are Unicode
        raise VmeSubtitleError("srt_text must be valid UTF-8 text") from exc
    if not source.strip() or len(source_bytes) > MAX_VME_SUBTITLE_SOURCE_BYTES:
        raise VmeSubtitleError(
            f"srt_text must contain 1 to {MAX_VME_SUBTITLE_SOURCE_BYTES} UTF-8 bytes"
        )
    normalized = source.replace("\r\n", "\n").replace("\r", "\n").strip()
    blocks = re.split(r"\n[ \t]*\n+", normalized)
    if not 1 <= len(blocks) <= MAX_VME_SUBTITLE_CUES:
        raise VmeSubtitleError(
            f"srt_text must contain 1 to {MAX_VME_SUBTITLE_CUES} cue blocks"
        )
    cues: list[VmeSubtitleCue] = []
    for index, block in enumerate(blocks):
        lines = [line.strip() for line in block.split("\n") if line.strip()]
        timestamp_index = 1 if len(lines) >= 2 and "-->" in lines[1] else 0
        if len(lines) <= timestamp_index + 1:
            raise VmeSubtitleError(f"srt cue {index + 1} is incomplete")
        match = _SRT_TIMESTAMP.fullmatch(lines[timestamp_index])
        if match is None:
            raise VmeSubtitleError(f"srt cue {index + 1} has an invalid timestamp")
        if timestamp_index == 1 and not lines[0]:
            raise VmeSubtitleError(f"srt cue {index + 1} has an invalid identifier")
        groups = match.groups()
        start = _timestamp_seconds(groups[0:4])
        end = _timestamp_seconds(groups[4:8])
        text = " ".join(lines[timestamp_index + 1 :])
        cues.append(_cue(start, end, text, field=f"srt cue {index + 1}"))
    return tuple(cues)


def normalize_subtitle_style(value: Any = None) -> dict[str, Any]:
    """Return a compiler-compatible, Linux-portable subtitle text style."""

    if value is None:
        raw: Mapping[str, Any] = {}
    elif isinstance(value, Mapping):
        raw = value
    else:
        raise VmeSubtitleError("text_style must be an object")
    unexpected = sorted(set(raw) - _STYLE_FIELDS)
    if unexpected:
        raise VmeSubtitleError(
            "text_style contains unsupported fields: " + ", ".join(unexpected)
        )
    style: dict[str, Any] = {
        "font_family": "DejaVu Sans",
        "font_size": 38,
        "color": "#ffffff",
        "box": True,
        "box_color": "#000000",
        "box_opacity": 0.35,
        "align": "center",
        "valign": "bottom",
        "stroke": True,
        "stroke_color": "#000000",
        "stroke_width": 2,
        "shadow": True,
    }
    style.update(dict(raw))
    family = style["font_family"]
    if not isinstance(family, str) or _FONT_FAMILY.fullmatch(family) is None:
        raise VmeSubtitleError("text_style.font_family is unsupported")
    for field in ("color", "box_color", "stroke_color"):
        color = style[field]
        if not isinstance(color, str) or _HEX_COLOR.fullmatch(color) is None:
            raise VmeSubtitleError(f"text_style.{field} must be a six-digit hex color")
        style[field] = color.lower()
    for field in ("box", "stroke", "shadow"):
        if not isinstance(style[field], bool):
            raise VmeSubtitleError(f"text_style.{field} must be boolean")
    font_size = style["font_size"]
    if (
        isinstance(font_size, bool)
        or not isinstance(font_size, int)
        or not 12 <= font_size <= 240
    ):
        raise VmeSubtitleError("text_style.font_size must be an integer from 12 to 240")
    stroke_width = style["stroke_width"]
    if (
        isinstance(stroke_width, bool)
        or not isinstance(stroke_width, int)
        or not 1 <= stroke_width <= 16
    ):
        raise VmeSubtitleError(
            "text_style.stroke_width must be an integer from 1 to 16"
        )
    box_opacity = _number(style["box_opacity"], "text_style.box_opacity")
    if not 0 <= box_opacity <= 1:
        raise VmeSubtitleError("text_style.box_opacity must be between 0 and 1")
    style["box_opacity"] = box_opacity
    if not isinstance(style["align"], str) or style["align"] not in {"left", "center", "right"}:
        raise VmeSubtitleError("text_style.align is unsupported")
    if not isinstance(style["valign"], str) or style["valign"] not in {"top", "middle", "bottom"}:
        raise VmeSubtitleError("text_style.valign is unsupported")
    if "font_weight" in style:
        font_weight = style["font_weight"]
        if not isinstance(font_weight, str) or font_weight.lower() not in {"normal", "bold"}:
            raise VmeSubtitleError("text_style.font_weight must be normal or bold")
        style["font_weight"] = font_weight.lower()
    for field, minimum, maximum in (
        ("line_spacing", 0, 48),
        ("max_chars_per_line", 12, 120),
        ("box_padding", 0, 48),
        ("shadow_offset", 1, 12),
    ):
        if field in style:
            int_val = style[field]
            if (
                isinstance(int_val, bool)
                or not isinstance(int_val, int)
                or not minimum <= int_val <= maximum
            ):
                raise VmeSubtitleError(
                    f"text_style.{field} must be an integer from {minimum} to {maximum}"
                )
    if "shadow_opacity" in style:
        shadow_opacity = _number(style["shadow_opacity"], "text_style.shadow_opacity")
        if not 0 <= shadow_opacity <= 1:
            raise VmeSubtitleError("text_style.shadow_opacity must be between 0 and 1")
        style["shadow_opacity"] = shadow_opacity
    return style


def normalize_subtitle_offset(value: Any) -> float:
    offset = _number(value, "start_offset_seconds")
    if not -MAX_VME_SUBTITLE_TIME_SECONDS <= offset <= MAX_VME_SUBTITLE_TIME_SECONDS:
        raise VmeSubtitleError("start_offset_seconds is outside the 24-hour timeline")
    return offset


def build_subtitle_clips(
    cues: Sequence[VmeSubtitleCue],
    *,
    track: int,
    start_offset_seconds: float,
    text_style: Mapping[str, Any],
    identity_namespace: str,
) -> tuple[dict[str, Any], ...]:
    """Project validated cues into deterministic, renderable VME text clips."""

    if not isinstance(track, int) or isinstance(track, bool) or not 0 <= track <= 200:
        raise VmeSubtitleError("track must be an integer from 0 to 200")
    if not isinstance(identity_namespace, str) or not re.fullmatch(
        r"[0-9a-f]{16}", identity_namespace
    ):
        raise VmeSubtitleError("identity namespace must be a 16-character digest")
    offset = normalize_subtitle_offset(start_offset_seconds)
    style = normalize_subtitle_style(text_style)
    if not 1 <= len(cues) <= MAX_VME_SUBTITLE_CUES:
        raise VmeSubtitleError(
            f"subtitle import must contain 1 to {MAX_VME_SUBTITLE_CUES} cues"
        )
    clips: list[dict[str, Any]] = []
    for index, cue in enumerate(cues):
        if not isinstance(cue, VmeSubtitleCue):
            raise VmeSubtitleError("subtitle cues were not normalized")
        start = cue.start_seconds + offset
        end = cue.end_seconds + offset
        if start < 0 or end > MAX_VME_SUBTITLE_TIME_SECONDS:
            raise VmeSubtitleError(
                f"subtitle cue {index + 1} falls outside the 24-hour timeline after offset"
            )
        start = round(start, 6)
        duration = round(end - start, 6)
        if duration < 0.001:
            raise VmeSubtitleError(
                f"subtitle cue {index + 1} is shorter than 1 ms after rounding"
            )
        clips.append(
            {
                "id": f"subtitle-{identity_namespace}-{index:04d}",
                "type": "text",
                "track": track,
                "timeline_start": start,
                "duration": duration,
                "text": cue.text,
                "text_style": dict(style),
                "source": "subtitle",
                "subtitle_index": index,
            }
        )
    return tuple(clips)


def normalize_subtitle_clip(value: Any, *, track: int, index: int) -> dict[str, Any]:
    """Validate the internal/public set-subtitle-clips command payload."""

    if (not isinstance(value, Mapping) or not _CLIP_FIELDS <= set(value)
            or set(value) - _CLIP_FIELDS - {"source_clip_id", "speech_batch_id"}):
        raise VmeSubtitleError(
            f"clips[{index}] must contain the exact subtitle clip fields"
        )
    if value.get("type") != "text" or value.get("source") != "subtitle":
        raise VmeSubtitleError(f"clips[{index}] must be a subtitle text clip")
    if value.get("track") != track:
        raise VmeSubtitleError(f"clips[{index}].track differs from the target track")
    subtitle_index = value.get("subtitle_index")
    if (
        isinstance(subtitle_index, bool)
        or not isinstance(subtitle_index, int)
        or not 0 <= subtitle_index < MAX_VME_SUBTITLE_CUES
    ):
        raise VmeSubtitleError(f"clips[{index}].subtitle_index is invalid")
    lineage = {}
    for field, limit in (("source_clip_id", 96), ("speech_batch_id", 160)):
        if field in value:
            identity = value[field]
            if not isinstance(identity, str) or re.fullmatch(
                rf"[A-Za-z0-9][A-Za-z0-9._:-]{{0,{limit - 1}}}", identity
            ) is None:
                raise VmeSubtitleError(f"clips[{index}].{field} must be a bounded opaque identifier")
            lineage[field] = identity
    # Set/inverse commands preserve already-edited layout and exact durations.
    # New cue/SRT imports retain their existing whitespace normalization.
    if not isinstance(value.get("text"), str) or len(value["text"]) > MAX_VME_SUBTITLE_TEXT_CHARS:
        raise VmeSubtitleError(f"clips[{index}].text is too large or not text")
    _cue(
        value.get("timeline_start"),
        _number(value.get("timeline_start"), f"clips[{index}].timeline_start")
        + _number(value.get("duration"), f"clips[{index}].duration"),
        value.get("text"),
        field=f"clips[{index}]",
    )
    return {
        "id": value.get("id"),
        "type": "text",
        "track": track,
        "timeline_start": value["timeline_start"],
        "duration": value["duration"],
        "text": value["text"],
        "text_style": normalize_subtitle_style(value.get("text_style")),
        "source": "subtitle",
        "subtitle_index": subtitle_index,
        **lineage,
    }


__all__ = [
    "MAX_VME_SUBTITLE_CUES",
    "MAX_VME_SUBTITLE_SOURCE_BYTES",
    "VmeSubtitleCue",
    "VmeSubtitleError",
    "build_subtitle_clips",
    "normalize_subtitle_clip",
    "normalize_subtitle_cues",
    "normalize_subtitle_offset",
    "normalize_subtitle_style",
    "parse_srt_subtitles",
]
