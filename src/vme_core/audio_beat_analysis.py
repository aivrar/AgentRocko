"""Pure bounded onset-energy analysis for decoded mono PCM.

The donor VME beat bridge mixed API validation, FFmpeg discovery, global job
registries, a mutable cache, decoding, and onset detection in one module.  AR
keeps only the deterministic analysis semantic here.  Native decoding and all
resource/process/artifact ownership live in the product runtime.
"""

from __future__ import annotations

import math
import operator
import sys
from array import array
from collections.abc import Callable, Mapping
from typing import Any, BinaryIO


BEAT_MAP_SCHEMA = "vme.beat-map/2"
BEAT_ANALYSIS_ENGINE_VERSION = "onset_energy_streaming_v2-ar2"
BEAT_ANALYSIS_BACKEND = "rolling_mapmul_rms_v1"
BEAT_ANALYSIS_SAMPLE_RATE = 11_025
BEAT_ANALYSIS_FRAME_MS = 32
BEAT_ANALYSIS_MAX_SECONDS = 30 * 60
BEAT_ANALYSIS_MAX_BEATS = 20_000
BEAT_ANALYSIS_READ_BYTES = 256 * 1024
BEAT_ANALYSIS_FREQUENCY_FOCUS = frozenset({"full", "low", "mid", "high"})


class AudioBeatAnalysisError(ValueError):
    """Decoded PCM or onset settings violate the qualified subset."""


class AudioBeatAnalysisCancelled(RuntimeError):
    """The caller cancelled deterministic analysis before completion."""


def normalize_audio_beat_settings(value: Mapping[str, Any]) -> dict[str, Any]:
    """Validate the exact donor-compatible fixed-focus onset subset."""

    if not isinstance(value, Mapping):
        raise AudioBeatAnalysisError("settings must be an object")
    unexpected = sorted(
        set(value)
        - {"algorithm", "frequency_focus", "sensitivity", "min_interval", "max_beats"}
    )
    if unexpected:
        raise AudioBeatAnalysisError(
            "settings contain unsupported fields: " + ", ".join(unexpected)
        )
    algorithm = value.get("algorithm", "onset_energy_v1")
    if algorithm != "onset_energy_v1":
        raise AudioBeatAnalysisError("algorithm must be onset_energy_v1")
    focus = value.get("frequency_focus", "full")
    if not isinstance(focus, str) or focus not in BEAT_ANALYSIS_FREQUENCY_FOCUS:
        raise AudioBeatAnalysisError("frequency_focus must be full, low, mid, or high")
    sensitivity = value.get("sensitivity", 0.65)
    if (
        isinstance(sensitivity, bool)
        or not isinstance(sensitivity, (int, float))
        or not math.isfinite(float(sensitivity))
        or not 0.0 <= float(sensitivity) <= 1.0
    ):
        raise AudioBeatAnalysisError("sensitivity must be between 0 and 1")
    minimum_interval = value.get("min_interval", 0.18)
    if (
        isinstance(minimum_interval, bool)
        or not isinstance(minimum_interval, (int, float))
        or not math.isfinite(float(minimum_interval))
        or not 0.05 <= float(minimum_interval) <= 2.0
    ):
        raise AudioBeatAnalysisError("min_interval must be between 0.05 and 2")
    max_beats = value.get("max_beats", BEAT_ANALYSIS_MAX_BEATS)
    if (
        isinstance(max_beats, bool)
        or not isinstance(max_beats, int)
        or not 1 <= max_beats <= BEAT_ANALYSIS_MAX_BEATS
    ):
        raise AudioBeatAnalysisError("max_beats must be between 1 and 20000")
    return {
        "algorithm": "onset_energy_v1",
        "frequency_focus": focus,
        "sensitivity": float(sensitivity),
        "min_interval": float(minimum_interval),
        "max_beats": max_beats,
    }


def _cancel(cancel_check: Callable[[], bool] | None) -> None:
    if cancel_check is not None and cancel_check():
        raise AudioBeatAnalysisCancelled("audio beat analysis was cancelled")


def _block_square_sum(samples: array, start: int, count: int) -> float:
    """Square one non-overlapping hop exactly once.

    Adjacent hop sums form the overlapping RMS windows.  This is the retained
    donor's linear-time ``map(operator.mul, ...)`` path without its mutable
    global collector or process concerns.
    """

    block = samples[start : start + count]
    total = float(sum(map(operator.mul, block, block)))
    if not math.isfinite(total):
        raise AudioBeatAnalysisError("decoded PCM contains a non-finite sample")
    return total


def _stream_energies(
    stream: BinaryIO,
    *,
    max_samples: int,
    cancel_check: Callable[[], bool] | None,
) -> tuple[list[float], int, int, int]:
    if not hasattr(stream, "read"):
        raise TypeError("stream must be a binary reader")
    if (
        isinstance(max_samples, bool)
        or not isinstance(max_samples, int)
        or max_samples < 1
    ):
        raise ValueError("max_samples must be positive")
    requested_frame = max(
        64,
        int(BEAT_ANALYSIS_SAMPLE_RATE * BEAT_ANALYSIS_FRAME_MS / 1000.0),
    )
    hop = max(32, requested_frame // 2)
    frame = hop * 2
    energies: list[float] = []
    samples = array("f")
    offset = 0
    previous_hop_square_sum: float | None = None
    total_samples = 0
    peak_buffer_samples = 0
    pending = b""
    while True:
        _cancel(cancel_check)
        chunk = stream.read(BEAT_ANALYSIS_READ_BYTES)
        if not isinstance(chunk, (bytes, bytearray)):
            raise AudioBeatAnalysisError("decoded PCM reader returned non-bytes data")
        if not chunk:
            break
        raw = pending + bytes(chunk)
        complete = len(raw) - len(raw) % 4
        pending = raw[complete:]
        if complete:
            decoded = array("f")
            decoded.frombytes(raw[:complete])
            if sys.byteorder != "little":
                decoded.byteswap()
            total_samples += len(decoded)
            if total_samples > max_samples:
                raise AudioBeatAnalysisError("decoded PCM exceeds its sample limit")
            # Bound the live PCM window independently of the reader chunk.
            # The decoded chunk itself is capped by BEAT_ANALYSIS_READ_BYTES;
            # this collector retains fewer than five hops between passes.
            segment_samples = hop * 4
            for decoded_offset in range(0, len(decoded), segment_samples):
                samples.extend(
                    decoded[decoded_offset : decoded_offset + segment_samples]
                )
                peak_buffer_samples = max(
                    peak_buffer_samples,
                    len(samples) - offset,
                )
                while len(samples) - offset >= hop:
                    if len(energies) % 4096 == 0:
                        _cancel(cancel_check)
                    square_sum = _block_square_sum(samples, offset, hop)
                    if previous_hop_square_sum is not None:
                        energies.append(
                            math.sqrt(
                                max(
                                    0.0,
                                    (previous_hop_square_sum + square_sum) / frame,
                                )
                            )
                        )
                    previous_hop_square_sum = square_sum
                    offset += hop
                if offset >= frame * 8:
                    del samples[:offset]
                    offset = 0
    if pending:
        raise AudioBeatAnalysisError("decoded PCM size is not aligned to f32le samples")
    if total_samples < 1:
        raise AudioBeatAnalysisError("audio decode produced no samples")
    remaining = len(samples) - offset
    if not energies:
        square_sum = previous_hop_square_sum or 0.0
        sample_count = hop if previous_hop_square_sum is not None else 0
        if remaining:
            square_sum += _block_square_sum(samples, offset, remaining)
            sample_count += remaining
        if sample_count:
            energies.append(math.sqrt(max(0.0, square_sum / sample_count)))
    return energies, total_samples, hop, peak_buffer_samples


def _estimate_bpm(beats: list[dict[str, Any]]) -> float | None:
    if len(beats) < 2:
        return None
    intervals: list[float] = []
    previous = float(beats[0]["time"])
    for beat in beats[1:]:
        current = float(beat["time"])
        interval = current - previous
        previous = current
        if 0.18 <= interval <= 2.5:
            intervals.append(interval)
    if not intervals:
        return None
    intervals.sort()
    bpm = 60.0 / intervals[len(intervals) // 2]
    while bpm < 70.0 and bpm * 2.0 <= 320.0:
        bpm *= 2.0
    while bpm > 180.0 and bpm / 2.0 >= 20.0:
        bpm /= 2.0
    return round(max(20.0, min(320.0, bpm)), 3)


def _detect_onsets(
    energies: list[float],
    *,
    hop_seconds: float,
    settings: Mapping[str, Any],
    cancel_check: Callable[[], bool] | None,
) -> tuple[list[dict[str, Any]], bool]:
    if len(energies) < 3:
        return [], False
    _cancel(cancel_check)
    sorted_energy = sorted(energies)
    noise_floor = sorted_energy[max(0, int(len(sorted_energy) * 0.35) - 1)]
    onset = [0.0] * len(energies)
    for index in range(1, len(energies)):
        if index % 4096 == 0:
            _cancel(cancel_check)
        start = max(0, index - 8)
        baseline = sum(energies[start:index]) / max(1, index - start)
        onset[index] = max(0.0, energies[index] - baseline)
    maximum_onset = max(onset) or 1.0
    maximum_energy = max(energies) or 1.0
    threshold = max(0.05, 0.42 - float(settings["sensitivity"]) * 0.30)
    minimum_gap = max(1, int(round(float(settings["min_interval"]) / hop_seconds)))
    last_index = -minimum_gap * 2
    candidates: list[tuple[int, float]] = []
    if energies[0] >= max(noise_floor * 1.35, maximum_energy * 0.25):
        candidates.append((0, min(1.0, energies[0] / maximum_energy)))
        last_index = 0
    truncated = False
    for index in range(1, len(onset) - 1):
        if index % 4096 == 0:
            _cancel(cancel_check)
        strength = onset[index] / maximum_onset
        if strength < threshold:
            continue
        if energies[index] < max(noise_floor * 1.12, 1e-6):
            continue
        if onset[index] < onset[index - 1] or onset[index] < onset[index + 1]:
            continue
        if index - last_index < minimum_gap:
            if candidates and strength > candidates[-1][1]:
                candidates[-1] = (index, strength)
                last_index = index
            continue
        candidates.append((index, strength))
        last_index = index
        if len(candidates) >= int(settings["max_beats"]):
            truncated = True
            break
    beats: list[dict[str, Any]] = []
    for index, (frame_index, strength) in enumerate(candidates):
        beat_in_bar = index % 4 + 1
        beats.append(
            {
                "time": round(frame_index * hop_seconds, 6),
                "strength": round(max(0.05, min(1.0, strength)), 4),
                "bar": index // 4 + 1,
                "beat": beat_in_bar,
                "kind": (
                    "downbeat"
                    if beat_in_bar == 1
                    else ("strong" if strength >= 0.72 else "beat")
                ),
            }
        )
    _cancel(cancel_check)
    return beats, truncated


def analyze_f32le_stream(
    stream: BinaryIO,
    *,
    settings: Mapping[str, Any],
    max_samples: int,
    cancel_check: Callable[[], bool] | None = None,
) -> dict[str, Any]:
    """Analyze a bounded FFmpeg-decoded mono f32le stream."""

    normalized = normalize_audio_beat_settings(settings)
    energies, sample_count, hop, peak_buffer_samples = _stream_energies(
        stream,
        max_samples=max_samples,
        cancel_check=cancel_check,
    )
    duration = sample_count / float(BEAT_ANALYSIS_SAMPLE_RATE)
    beats, beat_truncated = _detect_onsets(
        energies,
        hop_seconds=hop / float(BEAT_ANALYSIS_SAMPLE_RATE),
        settings=normalized,
        cancel_check=cancel_check,
    )
    return {
        "schema": BEAT_MAP_SCHEMA,
        "engine_version": BEAT_ANALYSIS_ENGINE_VERSION,
        "analysis_backend": BEAT_ANALYSIS_BACKEND,
        "source": {
            "mode": "audio_clip",
            "analysis": normalized,
        },
        "algorithm": normalized["algorithm"],
        "sample_rate": BEAT_ANALYSIS_SAMPLE_RATE,
        "channels": 1,
        "sample_format": "f32le",
        "duration": round(duration, 6),
        "estimated_bpm": _estimate_bpm(beats),
        "beat_count": len(beats),
        "truncated": beat_truncated,
        "streaming": {
            "energy_frames": len(energies),
            "peak_pcm_buffer_samples": peak_buffer_samples,
        },
        "beats": beats,
    }


__all__ = [
    "AudioBeatAnalysisCancelled",
    "AudioBeatAnalysisError",
    "BEAT_ANALYSIS_BACKEND",
    "BEAT_ANALYSIS_ENGINE_VERSION",
    "BEAT_ANALYSIS_FREQUENCY_FOCUS",
    "BEAT_ANALYSIS_FRAME_MS",
    "BEAT_ANALYSIS_MAX_BEATS",
    "BEAT_ANALYSIS_MAX_SECONDS",
    "BEAT_ANALYSIS_SAMPLE_RATE",
    "BEAT_MAP_SCHEMA",
    "analyze_f32le_stream",
    "normalize_audio_beat_settings",
]
