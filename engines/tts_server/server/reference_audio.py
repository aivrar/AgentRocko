"""Bounded, path-free preparation of VibeVoice reference audio.

The optional ``soundfile`` dependency is imported only when preparation is
actually requested.  Metadata is inspected before any samples are decoded;
short references are returned unchanged so the model remains their only
decoder.  Long references decode at most the retained 15-second donor bound.
"""

from __future__ import annotations

import math
import os
import stat
import tempfile
from pathlib import Path


MIN_REFERENCE_SAMPLE_RATE = 8_000
MAX_REFERENCE_SAMPLE_RATE = 96_000
MAX_REFERENCE_CHANNELS = 2
MAX_REFERENCE_AUDIO_FRAMES = MAX_REFERENCE_SAMPLE_RATE * 60 * 60
MAX_VIBEVOICE_REFERENCE_SECONDS = 15.0
MAX_REFERENCE_PREPARATION_SECONDS = 30.0


class VibeVoiceReferenceError(RuntimeError):
    """A VibeVoice reference could not be prepared without exposing a path."""


def _identity(path: Path) -> tuple[int, int, int, int, int, int, int]:
    observed = path.stat()
    return (
        int(observed.st_dev),
        int(observed.st_ino),
        int(observed.st_mode),
        int(observed.st_nlink),
        int(observed.st_size),
        int(observed.st_mtime_ns),
        int(observed.st_ctime_ns),
    )


def _real_regular_file(path: Path) -> tuple[Path, tuple[int, ...]]:
    try:
        observed = path.lstat()
        resolved = path.resolve(strict=True)
    except (OSError, RuntimeError, ValueError) as exc:
        raise VibeVoiceReferenceError(
            "VibeVoice reference audio is unavailable"
        ) from exc
    if (
        stat.S_ISLNK(observed.st_mode)
        or not stat.S_ISREG(observed.st_mode)
        or observed.st_nlink != 1
    ):
        raise VibeVoiceReferenceError(
            "VibeVoice reference audio is not a private regular file"
        )
    identity = _identity(resolved)
    if identity[3] != 1:
        raise VibeVoiceReferenceError(
            "VibeVoice reference audio is not a private regular file"
        )
    return resolved, identity


def prepare_vibevoice_reference_audio(
    source: Path,
    destination: Path,
    *,
    max_seconds: float = MAX_VIBEVOICE_REFERENCE_SECONDS,
) -> tuple[Path, bool]:
    """Return ``source`` when short, otherwise atomically create a bounded WAV.

    Errors intentionally use fixed path-free messages.  The caller owns and
    removes a returned destination.
    """

    if (
        isinstance(max_seconds, bool)
        or not isinstance(max_seconds, (int, float))
        or not math.isfinite(float(max_seconds))
        or not 0 < float(max_seconds) <= MAX_REFERENCE_PREPARATION_SECONDS
    ):
        raise VibeVoiceReferenceError("VibeVoice reference duration is invalid")
    source_path, source_identity = _real_regular_file(Path(source))
    try:
        import soundfile as sf

        info = sf.info(str(source_path))
        sample_rate = int(info.samplerate)
        channels = int(info.channels)
        frames = int(info.frames)
        if not MIN_REFERENCE_SAMPLE_RATE <= sample_rate <= MAX_REFERENCE_SAMPLE_RATE:
            raise VibeVoiceReferenceError(
                "VibeVoice reference sample rate is outside the supported bound"
            )
        if not 1 <= channels <= MAX_REFERENCE_CHANNELS:
            raise VibeVoiceReferenceError(
                "VibeVoice reference channel count is outside the supported bound"
            )
        if not 1 <= frames <= MAX_REFERENCE_AUDIO_FRAMES:
            raise VibeVoiceReferenceError(
                "VibeVoice reference frame count is outside the supported bound"
            )
        frame_limit = min(frames, int(sample_rate * float(max_seconds)))
        if frames <= frame_limit:
            if _identity(source_path) != source_identity:
                raise VibeVoiceReferenceError(
                    "VibeVoice reference audio changed during preparation"
                )
            return source_path, False

        output = Path(destination)
        output.parent.mkdir(parents=True, exist_ok=True)
        descriptor, partial_name = tempfile.mkstemp(
            prefix=f".{output.name}.", suffix=".partial", dir=output.parent
        )
        os.close(descriptor)
        partial = Path(partial_name)
        try:
            with sf.SoundFile(str(source_path), mode="r") as stream:
                if (
                    int(stream.samplerate) != sample_rate
                    or int(stream.channels) != channels
                    or int(stream.frames) != frames
                ):
                    raise VibeVoiceReferenceError(
                        "VibeVoice reference metadata changed during preparation"
                    )
                data = stream.read(
                    frames=frame_limit,
                    dtype="float32",
                    always_2d=True,
                )
            if len(data) != frame_limit:
                raise VibeVoiceReferenceError(
                    "VibeVoice reference audio ended before its metadata"
                )
            if _identity(source_path) != source_identity:
                raise VibeVoiceReferenceError(
                    "VibeVoice reference audio changed during preparation"
                )
            sf.write(
                str(partial),
                data,
                sample_rate,
                format="WAV",
                subtype="PCM_16",
            )
            partial_identity = _identity(partial)
            if partial_identity[3] != 1 or partial_identity[4] <= 0:
                raise VibeVoiceReferenceError(
                    "VibeVoice prepared reference is invalid"
                )
            os.replace(partial, output)
            return output.resolve(strict=True), True
        finally:
            try:
                partial.unlink(missing_ok=True)
            except OSError:
                pass
    except VibeVoiceReferenceError:
        raise
    except BaseException as exc:
        raise VibeVoiceReferenceError(
            "VibeVoice reference audio could not be prepared"
        ) from exc


__all__ = [
    "MAX_REFERENCE_AUDIO_FRAMES",
    "MAX_REFERENCE_CHANNELS",
    "MAX_REFERENCE_PREPARATION_SECONDS",
    "MAX_REFERENCE_SAMPLE_RATE",
    "MAX_VIBEVOICE_REFERENCE_SECONDS",
    "MIN_REFERENCE_SAMPLE_RATE",
    "VibeVoiceReferenceError",
    "prepare_vibevoice_reference_audio",
]
