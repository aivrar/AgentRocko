"""What the host measured about a finished media file, for the result the model reads (Source238).

Facts only, from the normalized ffprobe document the runtime already holds: no new process. Silence is not measured
here (that needs a decode pass), so the facts say "not_measured" rather than imply the audio is audible.
"""
from __future__ import annotations

from collections.abc import Mapping
from typing import Any


def _number(value: Any) -> int | float | None:
    return value if type(value) in (int, float) else None


def media_probe_facts(probe: Mapping[str, Any] | None) -> dict[str, Any] | None:
    """Duration, stream counts, the first video stream's size and the first audio stream's format."""
    if not isinstance(probe, Mapping):
        return None
    streams = [item for item in probe.get("streams") or () if isinstance(item, Mapping)]
    video = next((item for item in streams if item.get("codec_type") == "video"), {})
    audio = next((item for item in streams if item.get("codec_type") == "audio"), {})
    return {
        "measured_by": "ffprobe",
        "duration_seconds": _number(probe.get("duration_seconds")),
        "video_stream_count": _number(probe.get("video_stream_count")),
        "audio_stream_count": _number(probe.get("audio_stream_count")),
        "width": _number(video.get("width")),
        "height": _number(video.get("height")),
        "audio_channels": _number(audio.get("channels")),
        "audio_sample_rate_hz": _number(audio.get("sample_rate_hz")),
        "size_bytes": _number(probe.get("size_bytes")),
        "audio_silence": "not_measured",
    }
