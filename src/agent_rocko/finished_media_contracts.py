"""Strict, frontend-neutral contracts for CPU-first finished-media work.

The compiler in this module accepts declarative values only.  It never accepts
shell fragments, FFmpeg filters, paths, or command-line arguments from a
caller.  This keeps the remote API useful without turning it into a native
command escape hatch.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any


FINISHED_MEDIA_PLAN_SCHEMA_VERSION = 1
MAX_FINISHED_MEDIA_PLAN_BYTES = 64 * 1024
MAX_MEDIA_EQ_BANDS = 16
MEDIA_MODES = (
    "audio_finish",
    "audio_compose",
    "measure_loudness",
    "extract_frame",
    "video_finish",
    "extract_audio",
    "replace_audio",
    "add_audio",
    "remux",
)
MEDIA_CONTAINERS = ("json", "jpg", "flac", "m4a", "mkv", "mov", "mp3", "mp4", "ogg", "wav", "webm")
MEDIA_AUDIO_CODECS = (
    "aac",
    "copy",
    "flac",
    "libmp3lame",
    "libopus",
    "pcm_s16le",
    "pcm_s24le",
)
MEDIA_VIDEO_CODECS = ("mjpeg", "copy", "libaom-av1", "libvpx-vp9", "libx264", "libx265")

_ARTIFACT_ID = re.compile(r"^sha256:[0-9a-f]{64}$")
_PLAN_FIELDS = frozenset(
    {
        "schema_version",
        "mode",
        "input_artifact_id",
        "secondary_audio_artifact_id",
        "trim",
        "audio",
        "video",
        "output",
        "execution",
        "composition",
    }
)
_TRIM_FIELDS = frozenset({"start_seconds", "duration_seconds"})
_AUDIO_FIELDS = frozenset(
    {
        "fade_in_seconds",
        "fade_out_seconds",
        "gain_db",
        "target_lufs",
        "true_peak_db",
        "loudness_range_lu",
        "limiter_db",
        "compressor",
        "equalizer",
        "highpass_hz",
        "lowpass_hz",
        "denoise_db",
        "tempo",
        "pitch_policy",
    }
)
_COMPRESSOR_FIELDS = frozenset(
    {"threshold_db", "ratio", "attack_ms", "release_ms", "makeup_db"}
)
_EQ_FIELDS = frozenset({"frequency_hz", "width_q", "gain_db"})
_VIDEO_FIELDS = frozenset(
    {
        "width",
        "height",
        "fit",
        "fps",
        "sharpen",
        "denoise",
        "brightness",
        "contrast",
        "saturation",
    }
)
_OUTPUT_FIELDS = frozenset(
    {"container", "audio_codec", "video_codec", "sample_rate_hz", "channels", "pixel_format"}
)
_EXECUTION_FIELDS = frozenset({"threads", "timeout_seconds", "overwrite_audio_duration_policy"})


def _clone(value: Any) -> Any:
    try:
        encoded = json.dumps(
            value,
            ensure_ascii=False,
            allow_nan=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
    except (RecursionError, TypeError, ValueError) as exc:
        raise ValueError("media plan must contain finite JSON") from exc
    if len(encoded) > MAX_FINISHED_MEDIA_PLAN_BYTES:
        raise ValueError("media plan exceeds its byte limit")
    return json.loads(encoded)


def _mapping(value: Any, field: str, allowed: frozenset[str]) -> dict[str, Any]:
    if not isinstance(value, Mapping) or any(not isinstance(key, str) for key in value):
        raise TypeError(f"{field} must be an object")
    unexpected = sorted(set(value) - allowed)
    if unexpected:
        raise ValueError(f"{field} contains unsupported fields: {', '.join(unexpected)}")
    return dict(value)


def _artifact(value: Any, field: str) -> str:
    if not isinstance(value, str) or _ARTIFACT_ID.fullmatch(value) is None:
        raise ValueError(f"{field} must be a sha256 artifact identity")
    return value


def _number(
    value: Any,
    field: str,
    *,
    minimum: float,
    maximum: float,
    inclusive_minimum: bool = True,
) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TypeError(f"{field} must be numeric")
    try:
        result = float(value)
    except OverflowError as exc:
        raise ValueError(f"{field} is outside its allowed range") from exc
    if not math.isfinite(result):
        raise ValueError(f"{field} must be finite")
    lower_ok = result >= minimum if inclusive_minimum else result > minimum
    if not lower_ok or result > maximum:
        raise ValueError(f"{field} is outside its allowed range")
    return result


def _integer(value: Any, field: str, *, minimum: int, maximum: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not minimum <= value <= maximum:
        raise ValueError(f"{field} must be an integer between {minimum} and {maximum}")
    return value


def _format_number(value: float) -> str:
    return format(value, ".8g")


@dataclass(frozen=True)
class FinishedMediaPlan:
    """One immutable, declarative native-media transformation plan."""

    schema_version: int
    mode: str
    input_artifact_id: str
    secondary_audio_artifact_id: str | None
    trim: Mapping[str, Any]
    audio: Mapping[str, Any]
    video: Mapping[str, Any]
    output: Mapping[str, Any]
    execution: Mapping[str, Any]
    composition: Mapping[str, Any] | None = None

    def __post_init__(self) -> None:
        if isinstance(self.schema_version, bool) or self.schema_version != FINISHED_MEDIA_PLAN_SCHEMA_VERSION:
            raise ValueError("media plan schema_version is unsupported")
        if self.mode not in MEDIA_MODES:
            raise ValueError("media mode is unsupported")
        _artifact(self.input_artifact_id, "input_artifact_id")
        if self.secondary_audio_artifact_id is not None:
            _artifact(self.secondary_audio_artifact_id, "secondary_audio_artifact_id")
        if self.mode in {"replace_audio", "add_audio"}:
            if self.secondary_audio_artifact_id is None:
                raise ValueError(f"{self.mode} requires secondary_audio_artifact_id")
        elif self.secondary_audio_artifact_id is not None:
            raise ValueError("secondary audio is only valid for add_audio or replace_audio")

        trim = _mapping(self.trim, "trim", _TRIM_FIELDS)
        audio = _mapping(self.audio, "audio", _AUDIO_FIELDS)
        video = _mapping(self.video, "video", _VIDEO_FIELDS)
        output = _mapping(self.output, "output", _OUTPUT_FIELDS)
        execution = _mapping(self.execution, "execution", _EXECUTION_FIELDS)

        normalized_trim: dict[str, Any] = {}
        if "start_seconds" in trim:
            normalized_trim["start_seconds"] = _number(
                trim["start_seconds"], "trim.start_seconds", minimum=0, maximum=604_800
            )
        if "duration_seconds" in trim:
            normalized_trim["duration_seconds"] = _number(
                trim["duration_seconds"],
                "trim.duration_seconds",
                minimum=0,
                maximum=604_800,
                inclusive_minimum=False,
            )

        normalized_audio = self._audio(audio)
        if self.mode == "extract_frame":
            frame = _mapping(video, "video", frozenset({"width"}))
            normalized_video = {"width": _integer(frame["width"], "frame width", minimum=64, maximum=4096)} if "width" in frame else {}
        else:
            normalized_video = self._video(video)
        normalized_output = self._output(output)
        normalized_execution = self._execution(execution)
        if self.mode == "audio_compose":
            from .audio_composition import normalize_composition
            composition = normalize_composition(self.composition, self.input_artifact_id)
            if normalized_trim or normalized_video or set(normalized_audio) - {"target_lufs", "true_peak_db", "loudness_range_lu"}:
                raise ValueError("audio_compose accepts per-segment trims/gain and optional master loudness only")
            if normalized_output["video_codec"] is not None or normalized_output["audio_codec"] in {None, "copy"}:
                raise ValueError("audio_compose requires an encoded audio-only output")
            if normalized_output["channels"] not in {None, 1, 2}:
                raise ValueError("audio_compose supports mono or stereo output")
            object.__setattr__(self, "composition", composition)
        elif self.composition is not None:
            raise ValueError("composition is only valid for audio_compose")

        if self.mode == "measure_loudness":
            if normalized_audio or normalized_video or normalized_output["container"] != "json":
                raise ValueError("measure_loudness requires unchanged audio and a JSON report")
        elif self.mode == "extract_frame":
            if normalized_audio or set(normalized_video) - {"width"} or "duration_seconds" in normalized_trim or normalized_output["container"] != "jpg":
                raise ValueError("extract_frame accepts a timestamp, optional width and JPEG output only")
            if "width" in normalized_video and not 64 <= normalized_video["width"] <= 4096:
                raise ValueError("frame width must be between 64 and 4096")
            if normalized_output["pixel_format"] is not None:
                raise ValueError("frame pixel format is selected by the JPEG encoder")
        elif normalized_output["container"] in {"json", "jpg"} or normalized_output["video_codec"] == "mjpeg":
            raise ValueError("JSON/JPEG outputs are restricted to media inspections")

        if self.mode == "remux" and (
            normalized_trim or normalized_audio or normalized_video
        ):
            raise ValueError("remux cannot include transforms or trim")
        if self.mode in {"audio_finish", "extract_audio"} and normalized_video:
            raise ValueError(f"{self.mode} cannot include video transforms")
        if self.mode == "extract_audio" and normalized_output["video_codec"] is not None:
            raise ValueError("extract_audio cannot select a video codec")
        if self.mode == "audio_finish" and normalized_output["video_codec"] is not None:
            raise ValueError("audio_finish cannot select a video codec")
        if self.mode in {"video_finish", "replace_audio", "add_audio"}:
            if normalized_output["video_codec"] is None:
                raise ValueError(f"{self.mode} requires an output video codec")
        if self.mode in {"replace_audio", "add_audio"}:
            if normalized_output["audio_codec"] is None:
                raise ValueError(f"{self.mode} requires an output audio codec")
        if self.mode == "add_audio" and normalized_audio:
            raise ValueError(
                "add_audio does not accept a shared audio transform; finish each "
                "immutable track before combining them"
            )
        if self.mode == "remux" and (
            normalized_output["audio_codec"] not in {None, "copy"}
            or normalized_output["video_codec"] not in {None, "copy"}
        ):
            raise ValueError("remux codecs must be copy or null")
        if self.mode not in {"remux"} and normalized_output["audio_codec"] == "copy" and normalized_audio:
            raise ValueError("audio transforms cannot be combined with codec copy")
        if self.mode not in {"remux"} and normalized_output["video_codec"] == "copy" and normalized_video:
            raise ValueError("video transforms cannot be combined with codec copy")
        if normalized_output["audio_codec"] is None and any(
            normalized_output[field] is not None
            for field in ("sample_rate_hz", "channels")
        ):
            raise ValueError("audio output settings require an audio codec")
        if (
            normalized_output["video_codec"] is None
            and normalized_output["pixel_format"] is not None
        ):
            raise ValueError("pixel format requires a video codec")

        # Freeze only the freshly validated containers, never caller-owned values.
        if "compressor" in normalized_audio:
            normalized_audio["compressor"] = MappingProxyType(normalized_audio["compressor"])
        if "equalizer" in normalized_audio:
            normalized_audio["equalizer"] = tuple(
                MappingProxyType(band) for band in normalized_audio["equalizer"]
            )

        object.__setattr__(self, "trim", MappingProxyType(normalized_trim))
        object.__setattr__(self, "audio", MappingProxyType(normalized_audio))
        object.__setattr__(self, "video", MappingProxyType(normalized_video))
        object.__setattr__(self, "output", MappingProxyType(normalized_output))
        object.__setattr__(self, "execution", MappingProxyType(normalized_execution))
        _clone(self.as_dict())

    @staticmethod
    def _audio(value: Mapping[str, Any]) -> dict[str, Any]:
        result: dict[str, Any] = {}
        bounds = {
            "fade_in_seconds": (0.0, 600.0, False),
            "fade_out_seconds": (0.0, 600.0, False),
            "gain_db": (-60.0, 30.0, True),
            "target_lufs": (-36.0, -5.0, True),
            "true_peak_db": (-9.0, 0.0, True),
            "loudness_range_lu": (1.0, 50.0, True),
            "limiter_db": (-24.0, 0.0, True),
            "highpass_hz": (10.0, 20_000.0, True),
            "lowpass_hz": (20.0, 48_000.0, True),
            "denoise_db": (-80.0, -20.0, True),
            "tempo": (0.5, 2.0, True),
        }
        for field, (minimum, maximum, inclusive_minimum) in bounds.items():
            if field in value:
                result[field] = _number(
                    value[field],
                    f"audio.{field}",
                    minimum=minimum,
                    maximum=maximum,
                    inclusive_minimum=inclusive_minimum,
                )
        if "target_lufs" in result:
            result.setdefault("true_peak_db", -1.0)
            result.setdefault("loudness_range_lu", 11.0)
        if "highpass_hz" in result and "lowpass_hz" in result:
            if result["highpass_hz"] >= result["lowpass_hz"]:
                raise ValueError("audio high-pass frequency must be below low-pass")
        if "tempo" in result:
            policy = value.get("pitch_policy")
            if policy != "preserve_pitch":
                raise ValueError("audio tempo requires pitch_policy=preserve_pitch")
            result["pitch_policy"] = policy
        elif "pitch_policy" in value:
            raise ValueError("audio.pitch_policy is only valid with tempo")

        compressor = value.get("compressor")
        if compressor is not None:
            compressor = _mapping(compressor, "audio.compressor", _COMPRESSOR_FIELDS)
            if set(compressor) != _COMPRESSOR_FIELDS:
                raise ValueError("audio.compressor requires all compressor fields")
            result["compressor"] = {
                "threshold_db": _number(compressor["threshold_db"], "threshold_db", minimum=-60, maximum=0),
                "ratio": _number(compressor["ratio"], "ratio", minimum=1, maximum=20),
                "attack_ms": _number(compressor["attack_ms"], "attack_ms", minimum=0.01, maximum=2_000),
                "release_ms": _number(compressor["release_ms"], "release_ms", minimum=1, maximum=9_000),
                "makeup_db": _number(compressor["makeup_db"], "makeup_db", minimum=0, maximum=30),
            }

        equalizer = value.get("equalizer")
        if equalizer is not None:
            if (
                isinstance(equalizer, (str, bytes, bytearray))
                or not isinstance(equalizer, Sequence)
                or len(equalizer) > MAX_MEDIA_EQ_BANDS
            ):
                raise ValueError("audio.equalizer must contain at most 16 bands")
            bands = []
            for index, raw_band in enumerate(equalizer):
                band = _mapping(raw_band, f"audio.equalizer[{index}]", _EQ_FIELDS)
                if set(band) != _EQ_FIELDS:
                    raise ValueError("each equalizer band requires frequency_hz, width_q, and gain_db")
                bands.append(
                    {
                        "frequency_hz": _number(band["frequency_hz"], "frequency_hz", minimum=10, maximum=48_000),
                        "width_q": _number(band["width_q"], "width_q", minimum=0.1, maximum=20),
                        "gain_db": _number(band["gain_db"], "gain_db", minimum=-24, maximum=24),
                    }
                )
            if bands:
                result["equalizer"] = bands
        return result

    @staticmethod
    def _video(value: Mapping[str, Any]) -> dict[str, Any]:
        result: dict[str, Any] = {}
        if ("width" in value) != ("height" in value):
            raise ValueError("video width and height must be supplied together")
        if "width" in value:
            width = _integer(value["width"], "video.width", minimum=16, maximum=16_384)
            height = _integer(value["height"], "video.height", minimum=16, maximum=16_384)
            if width % 2 or height % 2:
                raise ValueError("video width and height must be even")
            result.update(width=width, height=height)
            fit = value.get("fit", "contain")
            if fit not in {"contain", "cover", "stretch"}:
                raise ValueError("video.fit is unsupported")
            result["fit"] = fit
        elif "fit" in value:
            raise ValueError("video.fit requires width and height")
        if "fps" in value:
            result["fps"] = _number(value["fps"], "video.fps", minimum=1, maximum=240)
        for field, minimum, maximum in (
            ("sharpen", 0.0, 2.0),
            ("denoise", 0.0, 10.0),
            ("brightness", -1.0, 1.0),
            ("contrast", 0.0, 2.0),
            ("saturation", 0.0, 3.0),
        ):
            if field in value:
                result[field] = _number(
                    value[field],
                    f"video.{field}",
                    minimum=minimum,
                    maximum=maximum,
                    inclusive_minimum=field not in {"contrast", "saturation"},
                )
        return result

    @staticmethod
    def _output(value: Mapping[str, Any]) -> dict[str, Any]:
        container = value.get("container")
        if container not in MEDIA_CONTAINERS:
            raise ValueError("output.container is unsupported")
        audio_codec = value.get("audio_codec")
        video_codec = value.get("video_codec")
        if audio_codec is not None and audio_codec not in MEDIA_AUDIO_CODECS:
            raise ValueError("output.audio_codec is unsupported")
        if video_codec is not None and video_codec not in MEDIA_VIDEO_CODECS:
            raise ValueError("output.video_codec is unsupported")
        if audio_codec is None and video_codec is None and container != "json":
            raise ValueError("at least one output codec is required")
        compatibility = {
            "json": {None}, "jpg": {None},
            "wav": {"pcm_s16le", "pcm_s24le"},
            "flac": {"flac"},
            "mp3": {"libmp3lame"},
            "ogg": {"libopus", "flac"},
            "m4a": {"aac"},
            "webm": {"libopus", "copy", None},
            "mp4": {"aac", "copy", None},
            "mov": {"aac", "copy", "pcm_s16le", "pcm_s24le", None},
            "mkv": set(MEDIA_AUDIO_CODECS) | {None},
        }
        if audio_codec not in compatibility[container]:
            raise ValueError("audio codec is incompatible with output container")
        video_compatibility = {
            "json": {None}, "jpg": {"mjpeg"},
            "webm": {"libaom-av1", "libvpx-vp9", "copy", None},
            "mp4": {"libaom-av1", "libx264", "libx265", "copy", None},
            "mov": {"libx264", "libx265", "copy", None},
            "mkv": set(MEDIA_VIDEO_CODECS) | {None},
            "flac": {None},
            "m4a": {None},
            "mp3": {None},
            "ogg": {None},
            "wav": {None},
        }
        if video_codec not in video_compatibility[container]:
            raise ValueError("video codec is incompatible with output container")
        result: dict[str, Any] = {
            "container": container,
            "audio_codec": audio_codec,
            "video_codec": video_codec,
            "sample_rate_hz": None,
            "channels": None,
            "pixel_format": None,
        }
        if value.get("sample_rate_hz") is not None:
            result["sample_rate_hz"] = _integer(
                value["sample_rate_hz"], "output.sample_rate_hz", minimum=8_000, maximum=384_000
            )
        if value.get("channels") is not None:
            result["channels"] = _integer(value["channels"], "output.channels", minimum=1, maximum=16)
        if value.get("pixel_format") is not None:
            if value["pixel_format"] not in {"yuv420p", "yuv422p", "yuv444p", "yuv420p10le"}:
                raise ValueError("output.pixel_format is unsupported")
            result["pixel_format"] = value["pixel_format"]
        return result

    @staticmethod
    def _execution(value: Mapping[str, Any]) -> dict[str, Any]:
        policy = value.get("overwrite_audio_duration_policy", "shortest")
        if policy not in {"shortest", "preserve_video"}:
            raise ValueError("execution overwrite-audio duration policy is unsupported")
        return {
            "threads": _integer(value.get("threads", 1), "execution.threads", minimum=1, maximum=32),
            "timeout_seconds": _integer(
                value.get("timeout_seconds", 3_600),
                "execution.timeout_seconds",
                minimum=1,
                maximum=86_395,
            ),
            "overwrite_audio_duration_policy": policy,
        }

    @property
    def plan_sha256(self) -> str:
        return hashlib.sha256(self.to_json()).hexdigest()

    @property
    def parent_artifact_ids(self) -> tuple[str, ...]:
        if self.composition is not None:
            return tuple(dict.fromkeys(segment["artifact_id"] for segment in self.composition["segments"]))
        values = [self.input_artifact_id]
        if self.secondary_audio_artifact_id is not None:
            values.append(self.secondary_audio_artifact_id)
        return tuple(values)

    def as_dict(self) -> dict[str, Any]:
        audio = dict(self.audio)
        if "compressor" in audio:
            audio["compressor"] = dict(audio["compressor"])
        if "equalizer" in audio:
            audio["equalizer"] = [dict(band) for band in audio["equalizer"]]
        return {
            "schema_version": self.schema_version,
            "mode": self.mode,
            "input_artifact_id": self.input_artifact_id,
            "secondary_audio_artifact_id": self.secondary_audio_artifact_id,
            "trim": dict(self.trim),
            "audio": audio,
            "video": dict(self.video),
            "output": dict(self.output),
            "execution": dict(self.execution),
            **({"composition": {**dict(self.composition), "segments": [dict(segment) for segment in self.composition["segments"]]}} if self.composition is not None else {}),
        }

    def to_json(self) -> bytes:
        return json.dumps(
            self.as_dict(),
            ensure_ascii=False,
            allow_nan=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> "FinishedMediaPlan":
        fields = _mapping(value, "media plan", _PLAN_FIELDS)
        if not (_PLAN_FIELDS - {"composition"}) <= set(fields):
            missing = sorted((_PLAN_FIELDS - {"composition"}) - set(fields))
            raise ValueError(f"media plan is missing fields: {', '.join(missing)}")
        return cls(**fields)


def compile_finished_media_arguments(
    plan: FinishedMediaPlan,
    *,
    ffmpeg_executable: str,
    input_path: str,
    output_path: str,
    input_duration_seconds: float | None,
    input_has_audio: bool,
    input_has_video: bool,
    secondary_audio_path: str | None = None,
    composition_sources: Mapping[str, Mapping[str, Any]] | None = None,
) -> tuple[str, ...]:
    """Compile one validated plan into explicit argv with no caller syntax."""

    if not isinstance(plan, FinishedMediaPlan):
        raise TypeError("plan must be FinishedMediaPlan")
    for field, value in (
        ("ffmpeg_executable", ffmpeg_executable),
        ("input_path", input_path),
        ("output_path", output_path),
    ):
        if not isinstance(value, str) or not value or "\x00" in value:
            raise ValueError(f"{field} must be nonempty path text")
    if plan.secondary_audio_artifact_id is not None and not secondary_audio_path:
        raise ValueError("secondary audio path is required by the plan")
    if plan.mode in {"measure_loudness", "extract_frame"}:
        from .media_inspection import compile_inspection
        return compile_inspection(plan, ffmpeg_executable, input_path, output_path,
                                  input_duration_seconds, input_has_audio, input_has_video)
    if plan.mode == "audio_compose":
        from .audio_composition import compile_audio_composition
        return compile_audio_composition(plan, ffmpeg_executable, output_path, composition_sources)
    if plan.mode in {"audio_finish", "extract_audio"} and not input_has_audio:
        raise ValueError("input artifact has no audio stream")
    if plan.mode in {"video_finish", "replace_audio", "add_audio"} and not input_has_video:
        raise ValueError("input artifact has no video stream")
    if plan.mode == "add_audio" and not input_has_audio:
        raise ValueError("add_audio requires an existing input audio stream")

    # Input seek/duration bound decoding before audio/video filtergraphs so
    # fade timestamps and loudness measurement apply to the trimmed output.
    args = [ffmpeg_executable, "-hide_banner", "-nostdin", "-y", "-loglevel", "error"]
    if "start_seconds" in plan.trim:
        args.extend(("-ss", _format_number(plan.trim["start_seconds"])))
    if "duration_seconds" in plan.trim:
        args.extend(("-t", _format_number(plan.trim["duration_seconds"])))
    args.extend(("-i", input_path))
    if secondary_audio_path is not None:
        if "duration_seconds" in plan.trim:
            args.extend(("-t", _format_number(plan.trim["duration_seconds"])))
        args.extend(("-i", secondary_audio_path))

    audio_filters: list[str] = []
    audio = plan.audio
    if "fade_in_seconds" in audio:
        audio_filters.append(f"afade=t=in:st=0:d={_format_number(audio['fade_in_seconds'])}")
    if "fade_out_seconds" in audio:
        duration = plan.trim.get("duration_seconds")
        if duration is None and input_duration_seconds is not None:
            duration = max(0.0, input_duration_seconds - plan.trim.get("start_seconds", 0.0))
        if duration is None or duration <= audio["fade_out_seconds"]:
            raise ValueError("fade-out requires known output duration longer than the fade")
        start = duration - audio["fade_out_seconds"]
        audio_filters.append(
            f"afade=t=out:st={_format_number(start)}:d={_format_number(audio['fade_out_seconds'])}"
        )
    if "gain_db" in audio:
        audio_filters.append(f"volume={_format_number(audio['gain_db'])}dB")
    if "compressor" in audio:
        compressor = audio["compressor"]
        audio_filters.append(
            "acompressor="
            f"threshold={_format_number(compressor['threshold_db'])}dB:"
            f"ratio={_format_number(compressor['ratio'])}:"
            f"attack={_format_number(compressor['attack_ms'])}:"
            f"release={_format_number(compressor['release_ms'])}:"
            f"makeup={_format_number(compressor['makeup_db'])}dB"
        )
    if "equalizer" in audio:
        for band in audio["equalizer"]:
            audio_filters.append(
                "equalizer="
                f"f={_format_number(band['frequency_hz'])}:"
                "width_type=q:"
                f"width={_format_number(band['width_q'])}:"
                f"g={_format_number(band['gain_db'])}"
            )
    if "highpass_hz" in audio:
        audio_filters.append(f"highpass=f={_format_number(audio['highpass_hz'])}")
    if "lowpass_hz" in audio:
        audio_filters.append(f"lowpass=f={_format_number(audio['lowpass_hz'])}")
    if "denoise_db" in audio:
        audio_filters.append(f"afftdn=nf={_format_number(audio['denoise_db'])}")
    if "tempo" in audio:
        audio_filters.append(f"atempo={_format_number(audio['tempo'])}")
    if "limiter_db" in audio:
        linear = 10 ** (audio["limiter_db"] / 20)
        audio_filters.append(f"alimiter=limit={_format_number(linear)}:level=false:latency=true")

    # Master loudness follows every requested audio transform.
    if "target_lufs" in audio:
        audio_filters.append(
            "loudnorm="
            f"I={_format_number(audio['target_lufs'])}:"
            f"TP={_format_number(audio['true_peak_db'])}:"
            f"LRA={_format_number(audio['loudness_range_lu'])}"
        )

    video_filters: list[str] = []
    video = plan.video
    if "width" in video:
        width, height = video["width"], video["height"]
        if video["fit"] == "stretch":
            video_filters.extend((f"scale={width}:{height}", "setsar=1"))
        elif video["fit"] == "contain":
            video_filters.extend(
                (
                    f"scale={width}:{height}:force_original_aspect_ratio=decrease",
                    f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2",
                )
            )
        else:
            video_filters.extend(
                (
                    f"scale={width}:{height}:force_original_aspect_ratio=increase",
                    f"crop={width}:{height}",
                )
            )
    if "fps" in video:
        video_filters.append(f"fps={_format_number(video['fps'])}")
    if video.get("sharpen", 0) > 0:
        video_filters.append(f"unsharp=5:5:{_format_number(video['sharpen'])}:5:5:0")
    if video.get("denoise", 0) > 0:
        amount = _format_number(video["denoise"])
        video_filters.append(f"hqdn3d={amount}:{amount}:{amount}:{amount}")
    eq_parts = []
    for field in ("brightness", "contrast", "saturation"):
        if field in video:
            eq_parts.append(f"{field}={_format_number(video[field])}")
    if eq_parts:
        video_filters.append("eq=" + ":".join(eq_parts))

    mode = plan.mode
    if mode in {"audio_finish", "extract_audio"}:
        args.extend(("-map", "0:a:0", "-vn"))
    elif mode == "replace_audio":
        args.extend(("-map", "0:v:0", "-map", "1:a:0"))
    elif mode == "add_audio":
        args.extend(("-map", "0:v:0", "-map", "0:a:0", "-map", "1:a:0"))
    else:
        args.extend(("-map", "0:v?", "-map", "0:a?"))

    if mode == "remux":
        args.extend(("-c", "copy"))
    else:
        if audio_filters:
            args.extend(("-af", ",".join(audio_filters)))
        if video_filters:
            args.extend(("-vf", ",".join(video_filters)))
        audio_codec = plan.output["audio_codec"]
        video_codec = plan.output["video_codec"]
        if audio_codec is not None:
            args.extend(("-c:a", audio_codec))
        elif mode not in {"video_finish"}:
            args.extend(("-an",))
        if video_codec is not None:
            args.extend(("-c:v", video_codec))
        if plan.output["sample_rate_hz"] is not None:
            args.extend(("-ar", str(plan.output["sample_rate_hz"])))
        if plan.output["channels"] is not None:
            args.extend(("-ac", str(plan.output["channels"])))
        if plan.output["pixel_format"] is not None:
            args.extend(("-pix_fmt", plan.output["pixel_format"]))
        if mode == "replace_audio" and plan.execution["overwrite_audio_duration_policy"] == "shortest":
            args.extend(("-shortest",))
    args.extend(("-threads", str(plan.execution["threads"]), "-map_metadata", "-1"))
    if plan.output["container"] in {"mp4", "mov", "m4a"}:
        args.extend(("-movflags", "+faststart"))
    args.extend(("-max_muxing_queue_size", "1024", output_path))
    return tuple(args)


def finished_media_capability_matrix() -> Mapping[str, Any]:
    """Return the honest native surface without probing or starting a process."""

    return MappingProxyType(
        {
            "schema_version": FINISHED_MEDIA_PLAN_SCHEMA_VERSION,
            "modes": list(MEDIA_MODES),
            "containers": list(MEDIA_CONTAINERS),
            "audio_codecs": list(MEDIA_AUDIO_CODECS),
            "video_codecs": list(MEDIA_VIDEO_CODECS),
            "audio_operations": [
                "trim",
                "fade_in",
                "fade_out",
                "gain",
                "target_lufs_normalization",
                "ebu_r128_and_true_peak_measurement",
                "true_peak_ceiling",
                "limiting",
                "compression",
                "parametric_equalizer",
                "high_pass",
                "low_pass",
                "conservative_fft_denoise",
                "resample",
                "channel_conversion",
                "bit_depth_by_pcm_codec",
                "time_stretch_preserve_pitch",
                "multi_segment_composition_and_crossfade",
            ],
            "video_operations": [
                "extract_audio",
                "time_selected_jpeg",
                "replace_audio",
                "add_audio_track",
                "remux",
                "scale_contain_cover_stretch",
                "frame_rate_conversion",
                "bounded_sharpen",
                "bounded_denoise",
                "brightness_contrast_saturation",
            ],
            "deferred_operations": [
                "two_pass_video_stabilization",
                "learned_restoration_and_enhancement",
            ],
            "loudness_normalization": {
                "calibration_passes_per_audio_stream": 2,
                "encoded_verification": "EBU R128 per selected audio stream",
                "public_measurement_mode": "measure_loudness",
                "perceptual_review": False,
            },
            "accepts_filesystem_paths": False,
            "accepts_ffmpeg_arguments": False,
            "accepts_filter_expressions": False,
            "gpu_required": False,
        }
    )


__all__ = [
    "FINISHED_MEDIA_PLAN_SCHEMA_VERSION",
    "MAX_FINISHED_MEDIA_PLAN_BYTES",
    "MAX_MEDIA_EQ_BANDS",
    "MEDIA_AUDIO_CODECS",
    "MEDIA_CONTAINERS",
    "MEDIA_MODES",
    "MEDIA_VIDEO_CODECS",
    "FinishedMediaPlan",
    "compile_finished_media_arguments",
    "finished_media_capability_matrix",
]
