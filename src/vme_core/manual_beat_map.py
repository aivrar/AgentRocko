"""Bounded deterministic manual-BPM beat maps for VME previews.

This is the useful, process-free part of the Linux VME donor's manual beat
tool.  It deliberately has no filesystem, cache, network, model, or runtime
dependency and rejects malformed inputs instead of silently guessing them.
"""

from __future__ import annotations

import math
from typing import Any


MANUAL_BEAT_MAP_SCHEMA = "vme.beat-map/2"
MANUAL_BEAT_MAP_ENGINE_VERSION = "manual_grid_v1"
MAX_MANUAL_BEAT_MAP_EVENTS = 20_000
MAX_MANUAL_BEAT_MAP_DURATION_SECONDS = 24 * 60 * 60


class ManualBeatMapError(ValueError):
    """A manual beat-map request is invalid or outside its public bounds."""


def _number(value: Any, field: str, minimum: float, maximum: float) -> float:
    if isinstance(value, bool):
        raise ManualBeatMapError(f"{field} must be a finite number")
    try:
        number = float(value)
    except (TypeError, ValueError) as exc:
        raise ManualBeatMapError(f"{field} must be a finite number") from exc
    if not math.isfinite(number) or not minimum <= number <= maximum:
        raise ManualBeatMapError(f"{field} is outside its allowed range")
    return number


def _event_limit(value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ManualBeatMapError("max_beats must be an integer")
    if not 1 <= value <= MAX_MANUAL_BEAT_MAP_EVENTS:
        raise ManualBeatMapError("max_beats is outside its allowed range")
    return value


def build_manual_beat_map(
    *,
    bpm: Any = 120.0,
    duration: Any = 0.0,
    offset: Any = 0.0,
    max_beats: Any = MAX_MANUAL_BEAT_MAP_EVENTS,
) -> dict[str, Any]:
    """Build one bounded 4/4 beat grid without performing an external effect."""

    normalized_bpm = _number(bpm, "bpm", 20.0, 320.0)
    normalized_duration = _number(
        duration,
        "duration",
        0.0,
        float(MAX_MANUAL_BEAT_MAP_DURATION_SECONDS),
    )
    normalized_offset = _number(
        offset,
        "offset",
        -3600.0,
        float(MAX_MANUAL_BEAT_MAP_DURATION_SECONDS),
    )
    event_limit = _event_limit(max_beats)
    period = 60.0 / normalized_bpm
    source = {
        "id": "beat_src",
        "mode": "manual_bpm",
        "audio_clip_id": "",
        "audio_track": 0,
        "bpm": normalized_bpm,
        "offset": normalized_offset,
        "time_signature": [4, 4],
        "duration": normalized_duration,
        "analysis": {
            "algorithm": MANUAL_BEAT_MAP_ENGINE_VERSION,
            "sensitivity": 0.65,
            "min_interval": 0.18,
            "frequency_focus": "full",
        },
    }
    events: list[dict[str, Any]] = []
    if normalized_duration > 0:
        index = max(
            0,
            int(math.ceil((0.0 - normalized_offset) / period - 1e-9)),
        )
        while len(events) < event_limit:
            event_time = normalized_offset + index * period
            if event_time > normalized_duration + 1e-9:
                break
            beat_in_bar = index % 4 + 1
            strong = beat_in_bar == 1
            events.append(
                {
                    "time": round(max(0.0, event_time), 6),
                    "strength": 1.0 if strong else 0.65,
                    "bar": index // 4 + 1,
                    "beat": beat_in_bar,
                    "kind": "downbeat" if strong else "beat",
                }
            )
            index += 1
    next_event_time = normalized_offset + (
        max(0, int(math.ceil((0.0 - normalized_offset) / period - 1e-9)))
        + len(events)
    ) * period
    return {
        "schema": MANUAL_BEAT_MAP_SCHEMA,
        "engine_version": MANUAL_BEAT_MAP_ENGINE_VERSION,
        "source": source,
        "period": round(period, 6),
        "beat_count": len(events),
        "truncated": bool(
            len(events) == event_limit
            and next_event_time <= normalized_duration + 1e-9
        ),
        "beats": events,
    }


__all__ = [
    "MANUAL_BEAT_MAP_ENGINE_VERSION",
    "MANUAL_BEAT_MAP_SCHEMA",
    "MAX_MANUAL_BEAT_MAP_DURATION_SECONDS",
    "MAX_MANUAL_BEAT_MAP_EVENTS",
    "ManualBeatMapError",
    "build_manual_beat_map",
]
