"""Typed public adaptation for transferred generic Omni private workers.

The private workers retain donor-compatible base64 request and response shapes.
This module is the deliberately small AR boundary around those shapes: public
callers use immutable artifact identities, requests are validated against a
closed engine/mode matrix, and private binary output is imported into the
product artifact authority before a result can leave the boundary.
"""

from __future__ import annotations

import base64
import binascii
import io
import hashlib
import struct
import json
import math
import re
import wave
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .omni_private_worker import (
    MAX_OMNI_WORKER_REQUEST_BYTES,
    OmniPrivateWorkerProtocolError,
    OmniPrivateWorkerUnsupported,
    require_omni_runtime_definition,
)
from .media_type_compatibility import same_verified_media_type
from .product_artifacts import (
    ProductArtifactCancellationError,
    ProductArtifactConflict,
    ProductArtifactManifest,
    ProductArtifactReference,
    ProductArtifactStore,
)


MAX_GENERIC_OMNI_INPUT_ARTIFACT_BYTES = 20 * 1024 * 1024
MAX_GENERIC_OMNI_OUTPUT_ARTIFACTS = 16
MAX_GENERIC_OMNI_OUTPUT_ARTIFACT_BYTES = 48 * 1024 * 1024
MAX_GENERIC_OMNI_PUBLIC_RESULT_BYTES = 8 * 1024 * 1024

_ARTIFACT_ID = re.compile(r"\Asha256:[0-9a-f]{64}\Z")
_PRIVATE_TRANSPORT_FIELDS = frozenset(
    {
        "endpoint",
        "file_path",
        "filename",
        "host",
        "output_path",
        "output_url",
        "path",
        "port",
        "route",
        "token",
        "url",
        "worker_token",
    }
)


@dataclass(frozen=True)
class GenericOmniFieldRule:
    """One public field rule and its optional private-worker translation."""

    kind: str
    required: bool = False
    minimum: float | None = None
    maximum: float | None = None
    max_chars: int | None = None
    min_chars: int | None = None
    enum: tuple[str, ...] = ()
    min_items: int | None = None
    max_items: int | None = None
    worker_field: str | None = None
    media_prefixes: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if self.kind not in {
            "artifact",
            "boolean",
            "integer",
            "integer_list",
            "json_object",
            "number",
            "number_list",
            "string",
            "string_list",
        }:
            raise ValueError("generic Omni field kind is unsupported")
        if not isinstance(self.required, bool):
            raise TypeError("generic Omni required flag must be boolean")
        if self.kind == "artifact" and not self.media_prefixes:
            raise ValueError("generic Omni artifact fields require media prefixes")
        if self.enum and self.kind != "string":
            raise ValueError("generic Omni enums must be string fields")

    def public_schema(self) -> dict[str, Any]:
        if self.kind == "artifact":
            schema: dict[str, Any] = {
                "type": "string",
                "pattern": "^sha256:[0-9a-f]{64}$",
                "x-agent-rocko-media-prefixes": list(self.media_prefixes),
            }
        elif self.kind == "boolean":
            schema = {"type": "boolean"}
        elif self.kind in {"integer", "number"}:
            schema = {"type": self.kind}
        elif self.kind == "string":
            schema = {"type": "string"}
        elif self.kind == "json_object":
            schema = {"type": "object", "maxProperties": 128}
        else:
            item_type = {
                "integer_list": "integer",
                "number_list": "number",
                "string_list": "string",
            }[self.kind]
            schema = {"type": "array", "items": {"type": item_type}}
        if self.minimum is not None:
            schema["minimum"] = self.minimum
        if self.maximum is not None:
            schema["maximum"] = self.maximum
        if self.max_chars is not None:
            schema["maxLength"] = self.max_chars
        if self.min_chars is not None:
            schema["minLength"] = self.min_chars
        if self.enum:
            schema["enum"] = list(self.enum)
        if self.min_items is not None:
            schema["minItems"] = self.min_items
        if self.max_items is not None:
            schema["maxItems"] = self.max_items
        return schema


def _string(
    *,
    required: bool = False,
    maximum: int = 32_000,
    minimum: int | None = None,
    enum: Sequence[str] = (),
) -> GenericOmniFieldRule:
    return GenericOmniFieldRule(
        "string", required=required, min_chars=minimum, max_chars=maximum, enum=tuple(enum)
    )


def _integer(
    minimum: int,
    maximum: int,
    *,
    required: bool = False,
) -> GenericOmniFieldRule:
    return GenericOmniFieldRule(
        "integer", required=required, minimum=minimum, maximum=maximum
    )


def _number(
    minimum: float,
    maximum: float,
    *,
    required: bool = False,
) -> GenericOmniFieldRule:
    return GenericOmniFieldRule(
        "number", required=required, minimum=minimum, maximum=maximum
    )


def _artifact(
    worker_field: str,
    *media_prefixes: str,
    required: bool = False,
) -> GenericOmniFieldRule:
    return GenericOmniFieldRule(
        "artifact",
        required=required,
        worker_field=worker_field,
        media_prefixes=tuple(media_prefixes),
    )


_MODEL_PARAMS = GenericOmniFieldRule("json_object")
_BOOL = GenericOmniFieldRule("boolean")
_TEXT = _string(maximum=32_000)
_REQUIRED_TEXT = _string(required=True, maximum=32_000)
_AUDIO = _artifact("audio", "audio/")
_IMAGE = _artifact("image", "image/")
_VIDEO = _artifact("video", "video/")

_CHAT_BASE = {
    "text": _TEXT,
    "max_new_tokens": _integer(1, 32_768),
    "temperature": _number(0.0, 5.0),
    "top_p": _number(0.0, 1.0),
    "model_params": _MODEL_PARAMS,
}
_CHAT_IMAGE = {**_CHAT_BASE, "image_artifact_id": _IMAGE}

_TTS = {
    "text": _REQUIRED_TEXT,
    "voice": _string(maximum=256),
    "response_format": _string(maximum=16, enum=("wav",)),
    "speed": _number(0.25, 4.0),
    "model_params": _MODEL_PARAMS,
}

_MOSS_MODEL_PARAMS = {
    "moss_tts": {
        "language": _string(maximum=64), "voice": _string(maximum=256),
        "seed": _integer(-1, 2**31 - 1), "max_new_frames": _integer(1, 7500),
        "temperature": _number(0.1, 3.0), "top_p": _number(0.0, 1.0),
        "top_k": _integer(0, 2**31 - 1),
        "repetition_penalty": GenericOmniFieldRule("number", minimum=0.01),
        "codec_chunk_frames": _integer(0, 7500),
    },
    "moss_sfx": {
        "prompt": _string(maximum=32_000), "seconds": _number(0.1, 30.0),
        "duration_s": _number(0.1, 30.0), "steps": _integer(1, 200),
        "cfg_scale": _number(0.0, 20.0), "sigma_shift": _number(0.0, 20.0),
        "seed": _integer(0, 2**31 - 1), "negative_prompt": _string(maximum=32_000),
    },
}
_MOSS_PARAMETER_HINTS = {
    "language": "Blank lets MOSS infer the language. Examples: English, Spanish, Chinese.",
    "voice": "Optional language alias; the top-level voice and explicit language take priority.",
    "seed": "Speech: -1 or blank chooses a random seed. Sound effects default to 0.",
    "max_new_frames": "Maximum audio frames, 1 to 7500. Worker default: 2048 (or its configured environment limit).",
    "temperature": "Speech randomness, 0.1 to 3. Worker default: 1.7.",
    "top_p": "Speech nucleus sampling, 0 to 1. Worker default: 0.8.",
    "top_k": "Speech top-K sampling. Worker default: 25; 0 disables top-K filtering.",
    "repetition_penalty": "Positive speech repetition penalty; AR accepts 0.01 and above. Worker default: 1.",
    "codec_chunk_frames": "Audio decoding chunk size, 0 to 7500 frames. Worker default: 0.",
    "seconds": "Sound-effect duration, 0.1 to 30 seconds. Worker default: 10.",
    "duration_s": "Legacy duration alias. Use either Seconds or this field, not both.",
    "steps": "Sound-effect inference steps, 1 to 200. Worker default: 100.",
    "cfg_scale": "Sound-effect guidance, 0 to 20. Worker default: 4.",
    "sigma_shift": "Sound-effect noise-schedule shift, 0 to 20. Worker default: 5.",
    "prompt": "Optional override of the main sound-effect description.",
}

AUDIO_LAB_SAMPLERS = (
    "dpmpp-3m-sde", "dpmpp-2m-sde", "dpmpp-2m", "k-heun", "k-lms",
    "k-dpmpp-2s-ancestral", "k-dpm-2", "k-dpm-fast", "k-dpm-adaptive",
    "v-ddim", "v-ddim-cfgpp", "euler", "rk4", "dpmpp", "pingpong",
)

_AUDIO_LAB_GENERATE = {
    "prompt": _REQUIRED_TEXT,
    "negative_prompt": _string(maximum=32_000),
    "duration_s": _number(1.0, 120.0),
    "steps": _integer(1, 500),
    "cfg_scale": _number(0.0, 20.0),
    "sigma_min": _number(0.0, 1_000_000.0),
    "sigma_max": _number(0.0, 1_000_000.0),
    "sampler": _string(maximum=64, enum=AUDIO_LAB_SAMPLERS),
    "seed": _integer(0, 2**31 - 1),
    "num_waveforms_per_prompt": _integer(1, 16),
    "control_audio_artifact_id": _artifact("control_audio_base64", "audio/"),
    "control_sample_rate": _integer(8_000, 192_000),
    "control_type": _string(maximum=32, enum=("melody", "rhythm", "dynamics", "audio")),
    "control_strength": _number(0.0, 2.0),
}
_AUDIO_LAB_UNCONDITIONAL = {
    key: value
    for key, value in _AUDIO_LAB_GENERATE.items()
    if key
    in {
        "duration_s",
        "steps",
        "sigma_min",
        "sigma_max",
        "sampler",
        "seed",
    }
}
_INIT_AUDIO = _artifact("init_audio_base64", "audio/", required=True)
_AUDIO_BASE64 = _artifact("audio_base64", "audio/", required=True)
_LATENT_BASE64 = _artifact(
    "latent_base64",
    "application/x-pytorch-tensor",
    "application/octet-stream",
    required=True,
)

_ACE_GENERATE = {
    "prompt": _REQUIRED_TEXT,
    "lyrics": _string(maximum=128_000),
    "negative_prompt": _string(maximum=32_000),
    "duration_s": _number(1.0, 240.0),
    "steps": _integer(2, 200),
    "cfg_scale": _number(0.0, 20.0),
    "guidance_interval": GenericOmniFieldRule("number_list", min_items=2, max_items=2),
    "scheduler": _string(maximum=16, enum=("euler", "heun", "dpmpp")),
    "shift": _number(1.0, 5.0),
    "infer_method": _string(maximum=3, enum=("ode", "sde")),
    "use_adg": _BOOL,
    "dcw_enabled": _BOOL,
    "dcw_mode": _string(maximum=16, enum=("low", "high", "double", "pix")),
    "dcw_scaler": _number(0.0, 1.0),
    "dcw_high_scaler": _number(0.0, 1.0),
    "dcw_wavelet": _string(maximum=16, enum=("haar", "db2", "db4", "sym4", "sym8", "coif2")),
    "thinking": _BOOL,
    "use_cot_caption": _BOOL,
    "use_cot_metas": _BOOL,
    "use_cot_language": _BOOL,
    "use_cot_lyrics": _BOOL,
    "vocal_language": _string(maximum=16),
    "lm_temperature": _number(0.0, 2.0),
    "lm_cfg_scale": _number(1.0, 5.0),
    "lm_top_k": _integer(0, 200),
    "lm_top_p": _number(0.0, 1.0),
    "use_constrained_decoding": _BOOL,
    "enable_normalization": _BOOL,
    "normalization_db": _number(-12.0, 0.0),
    "fade_in_s": _number(0.0, 30.0),
    "fade_out_s": _number(0.0, 30.0),
    "audio_codes": _string(maximum=262_144),
    "timesteps": GenericOmniFieldRule("number_list", max_items=64),
    "batch_size": _integer(1, 8),
    "reference_audio_artifact_id": _artifact("reference_audio_base64", "audio/"),
    "reference_sample_rate": _integer(8_000, 192_000),
    "audio_cover_strength": _number(0.0, 1.0),
    "cover_noise_strength": _number(0.0, 1.0),
    "velocity_norm_threshold": _number(0.0, 5.0),
    "velocity_ema_factor": _number(0.0, 0.5),
    "bpm": _integer(30, 300),
    "keyscale": _string(maximum=32),
    "timesignature": _string(maximum=16),
    "seed": _integer(0, 2**31 - 1),
    "overlapped_decode": _BOOL,
}

_ACE_LM_SAMPLE = {
    "lm_temperature": _number(0.0, 2.0),
    "lm_top_k": _integer(0, 200),
    "lm_top_p": _number(0.0, 1.0),
    "use_constrained_decoding": _BOOL,
}


def _ace_with(*, prompt_required: bool = True, **extra: GenericOmniFieldRule):
    values = dict(_ACE_GENERATE)
    if not prompt_required:
        values["prompt"] = _TEXT
    values.update(extra)
    return values


_OPERATION_SCHEMAS: dict[str, dict[str, Mapping[str, GenericOmniFieldRule]]] = {
    "groova_music": {
        "generate": {
            "prompt": _string(required=True, maximum=8192, minimum=1),
            "lyrics": _string(maximum=24000),
            "cot": _BOOL,
        }
    },
    "yue2": {mode: {
        "prompt": _string(required=True, maximum=8192, minimum=1),
        "lyrics": _string(maximum=24000),
        "planning": _string(enum=("full", "melody", "off")),
        "abc": _string(maximum=96 * 1024),
        "seed": _integer(0, 2**63 - 1), "max_duration_s": _number(1, 983),
        "steps": _integer(1, 64), "temperature": _number(0, 5),
        "top_p": _number(.01, 1), "top_k": _integer(1, 32768),
        "repetition_penalty": _number(.01, 10), "cfg_scale": _number(0, 10),
        "abc_temperature": _number(0, 5),
        "semantic_prefix_artifact_id": GenericOmniFieldRule("artifact", worker_field="semantic_prefix_json",
            media_prefixes=("application/json",)),
    } for mode in ("generate", "plan")},
    "ace_step": {
        "analyze_audio": {
            "audio_artifact_id": _AUDIO_BASE64,
            "sample_rate": _integer(8_000, 192_000),
        },
        "audio_to_audio": _ace_with(
            init_audio_artifact_id=_INIT_AUDIO,
            init_sample_rate=_integer(8_000, 192_000),
            init_noise_level=_number(0.0, 1.0),
        ),
        "complete": _ace_with(
            prompt_required=False,
            init_audio_artifact_id=_INIT_AUDIO,
            track_names=GenericOmniFieldRule(
                "string_list", required=True, min_items=1, max_items=12
            ),
        ),
        "cover": _ace_with(
            init_audio_artifact_id=_INIT_AUDIO,
            init_sample_rate=_integer(8_000, 192_000),
        ),
        "create_sample": {
            "query": _string(required=True, maximum=32_000),
            "instrumental": _BOOL,
            "vocal_language": _string(maximum=16),
            **_ACE_LM_SAMPLE,
        },
        "edit": _ace_with(
            init_audio_artifact_id=_INIT_AUDIO,
            init_sample_rate=_integer(8_000, 192_000),
            edit_mode=_string(required=True, maximum=16, enum=("only_lyrics", "remix")),
            source_prompt=_string(maximum=32_000),
            source_lyrics=_string(maximum=128_000),
        ),
        "extend": _ace_with(
            init_audio_artifact_id=_INIT_AUDIO,
            init_sample_rate=_integer(8_000, 192_000),
            extend_mode=_string(required=True, maximum=16, enum=("prepend", "append")),
            extend_duration_s=_number(1.0, 300.0),
        ),
        "extract": _ace_with(
            prompt_required=False,
            init_audio_artifact_id=_INIT_AUDIO,
            track_name=_string(required=True, minimum=2, maximum=32),
        ),
        "format_sample": {
            "prompt": _REQUIRED_TEXT,
            "lyrics": _string(maximum=128_000),
            "bpm": _integer(30, 300),
            "duration_s": _number(1.0, 600.0),
            "keyscale": _string(maximum=32),
            "timesignature": _string(maximum=16),
            "vocal_language": _string(maximum=16),
            **_ACE_LM_SAMPLE,
        },
        "generate": _ACE_GENERATE,
        "lego": _ace_with(
            prompt_required=False,
            init_audio_artifact_id=_INIT_AUDIO,
            track_name=_string(required=True, minimum=2, maximum=32),
        ),
        "lyric2vocal": _ACE_GENERATE,
        "simple": _ace_with(prompt_required=False, query=_REQUIRED_TEXT, instrumental=_BOOL),
        "repaint": _ace_with(
            init_audio_artifact_id=_INIT_AUDIO,
            init_sample_rate=_integer(8_000, 192_000),
            mask_start_s=_number(0.0, 240.0, required=True),
            mask_end_s=_number(0.0, 240.0, required=True),
        ),
        "text2samples": _ACE_GENERATE,
        "train_lora": {
            "adapter_name": _string(required=True, minimum=2, maximum=64),
            "audio_artifact_id": _AUDIO_BASE64,
            "sample_rate": _integer(8_000, 192_000),
            "prompt": _REQUIRED_TEXT,
            "lyrics": _string(maximum=128_000),
            "rank": _integer(2, 64),
            "alpha": _integer(1, 128),
            "steps": _integer(1, 2000),
            "learning_rate": _number(1e-6, 1e-2),
            "seed": _integer(0, 2**31 - 1),
        },
        "understand": {
            "audio_codes": _string(required=True, maximum=262_144),
            **_ACE_LM_SAMPLE,
        },
        "vocal_to_bgm": _ace_with(
            prompt_required=False,
            init_audio_artifact_id=_INIT_AUDIO,
            init_sample_rate=_integer(8_000, 192_000),
        ),
    },
    "audio_lab": {
        "audio_to_audio": {
            **_AUDIO_LAB_GENERATE,
            "num_waveforms_per_prompt": _integer(1, 1),
            "init_audio_artifact_id": _INIT_AUDIO,
            "init_sample_rate": _integer(8_000, 192_000),
            "init_noise_level": _number(0.0, 1.0),
        },
        "clap_score": {
            "text": _REQUIRED_TEXT,
            "audio_artifact_id": _AUDIO_BASE64,
            "sample_rate": _integer(8_000, 192_000),
        },
        "generate": _AUDIO_LAB_GENERATE,
        "inpaint": {
            **_AUDIO_LAB_GENERATE,
            "num_waveforms_per_prompt": _integer(1, 1),
            "init_audio_artifact_id": _INIT_AUDIO,
            "init_sample_rate": _integer(8_000, 192_000),
            "mask_start_s": _number(0.0, 180.0, required=True),
            "mask_end_s": _number(0.0, 180.0, required=True),
        },
        "unconditional": _AUDIO_LAB_UNCONDITIONAL,
        "vae_decode": {
            "latent_artifact_id": _LATENT_BASE64,
            "shape": GenericOmniFieldRule("integer_list", min_items=3, max_items=3),
        },
        "vae_encode": {
            "audio_artifact_id": _AUDIO_BASE64,
            "sample_rate": _integer(8_000, 192_000),
        },
        "vae_reconstruct": {
            "audio_artifact_id": _AUDIO_BASE64,
            "sample_rate": _integer(8_000, 192_000),
        },
    },
    "anygpt": {"chat": _CHAT_BASE},
    "minicpm_o": {
        "chat": {
            **_CHAT_BASE,
            "image_artifact_id": _IMAGE,
            "audio_artifact_id": _AUDIO,
        },
        "speech": {**_TTS, "speed": _number(1.0, 1.0)},
    },
    "moss_sfx": {
        "sound_effect": {
            "text": _REQUIRED_TEXT,
            "model_params": _MODEL_PARAMS,
        }
    },
    "moss_tts": {"speech": _TTS},
    "nemotron_nano_omni": {"chat": _CHAT_IMAGE},
    "qwen3_omni": {"caption": _CHAT_IMAGE, "chat": _CHAT_IMAGE},
    "qwen_omni_3b": {"chat": _CHAT_IMAGE},
    "qwen_omni_7b": {"chat": _CHAT_IMAGE},
}


@dataclass(frozen=True)
class PreparedGenericOmniInvocation:
    engine_id: str
    mode: str
    worker_payload: Mapping[str, Any] = field(repr=False)
    input_artifact_ids: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        object.__setattr__(self, "worker_payload", dict(self.worker_payload))
        object.__setattr__(
            self, "input_artifact_ids", tuple(dict.fromkeys(self.input_artifact_ids))
        )


@dataclass(frozen=True)
class PreparedAudioLabRankedRequest:
    """One bounded audio request ranked by an explicitly loaded CLAP scorer."""

    generation_payload: Mapping[str, Any] = field(repr=False)
    score_prompt: str = field(repr=False)
    n_requested: int = 4
    requested_seed: int | None = None
    clap_variant: str | None = None
    score_worker_id: str | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "generation_payload", dict(self.generation_payload))


_AUDIO_LAB_RANKED_RULES = {
    key: rule
    for key, rule in _AUDIO_LAB_GENERATE.items()
    if key != "num_waveforms_per_prompt"
}
_AUDIO_LAB_RANKED_RULES.update(
    {
        "n": _integer(1, MAX_GENERIC_OMNI_OUTPUT_ARTIFACTS),
        "clap_variant": _string(maximum=128),
        "score_prompt": _string(maximum=32_000),
    }
)


def _ranked_rules(engine_id: str):
    if engine_id == "audio_lab":
        return _AUDIO_LAB_RANKED_RULES
    if engine_id == "ace_step":
        return {**_ACE_GENERATE, "batch_size": _integer(1, 1), "n": _integer(1, MAX_GENERIC_OMNI_OUTPUT_ARTIFACTS),
                "clap_variant": _string(maximum=128), "score_prompt": _string(maximum=32_000),
                "score_worker_id": _string(required=True, maximum=192)}
    raise ValueError("Ranked generation supports Audio Lab and ACE-Step")


def audio_lab_ranked_public_schema(engine_id: str = "audio_lab") -> dict[str, Any]:
    """Return the path-free schema for AR's application-only ranked mode."""
    rules = _ranked_rules(engine_id)
    properties = {name: rules[name].public_schema() for name in sorted(rules)}
    properties["n"].update(default=4, title="Candidates", description="Generated in sequence to bound memory use; each saved candidate is then scored by CLAP.")
    return {
        "schema_version": 1,
        "engine_id": engine_id,
        "mode": "generate_ranked",
        "streaming_supported": False,
        "type": "object",
        "additionalProperties": False,
        "required": [name for name, rule in rules.items() if rule.required],
        "properties": properties,
        "private_base64_accepted": False,
        "private_paths_accepted": False,
        "application_composed": True,
    }


def prepare_audio_lab_ranked_request(
    request: Mapping[str, Any],
    engine_id: str = "audio_lab",
) -> PreparedAudioLabRankedRequest:
    """Validate ranked controls without materializing content or loading models."""

    if not isinstance(request, Mapping):
        raise TypeError("request must be an object")
    rules = _ranked_rules(engine_id)
    unexpected = sorted(set(request) - set(rules))
    if unexpected:
        raise ValueError(f"generic Omni request field is unsupported: {unexpected[0]}")
    for name, rule in rules.items():
        if rule.required and request.get(name) in (None, ""):
            raise ValueError(f"generic Omni request requires field {name}")
    normalized: dict[str, Any] = {}
    for name, value in request.items():
        if value is None:
            continue
        if rules[name].kind == "artifact":
            if not isinstance(value, str) or not _ARTIFACT_ID.fullmatch(value):
                raise ValueError(f"request.{name} must be an artifact identity")
            normalized[name] = value
        else:
            normalized[name] = _validate_scalar(name, rules[name], value)
    prompt = normalized.get("prompt")
    if not isinstance(prompt, str) or not prompt.strip():
        raise ValueError("request.prompt must be nonempty text")
    score_prompt = normalized.pop("score_prompt", None)
    if score_prompt is None:
        score_prompt = prompt
    elif not score_prompt.strip():
        raise ValueError("request.score_prompt must be nonempty text when present")
    n_requested = normalized.pop("n", 4)
    clap_variant = normalized.pop("clap_variant", None)
    requested_seed = normalized.get("seed")
    score_worker_id = normalized.pop("score_worker_id", None)
    if engine_id == "audio_lab":
        normalized["num_waveforms_per_prompt"] = 1
    return PreparedAudioLabRankedRequest(
        generation_payload=normalized,
        score_prompt=score_prompt,
        n_requested=n_requested,
        requested_seed=requested_seed,
        clap_variant=clap_variant,
        score_worker_id=score_worker_id,
    )


def _operation_rules(
    engine_id: str, mode: str
) -> tuple[Mapping[str, GenericOmniFieldRule], Any]:
    runtime = require_omni_runtime_definition(engine_id)
    operation = runtime.operation(mode)
    if not operation.supported:
        raise OmniPrivateWorkerUnsupported(
            operation.unsupported_reason or "generic Omni operation is unsupported"
        )
    try:
        rules = _OPERATION_SCHEMAS[engine_id][mode]
    except KeyError:
        raise OmniPrivateWorkerProtocolError(
            f"public generic Omni schema is missing for {engine_id}/{mode}"
        ) from None
    return rules, operation


def validate_generic_omni_schema_coverage() -> None:
    """Prove every supported transferred operation has one public schema."""

    for engine_id, modes in _OPERATION_SCHEMAS.items():
        runtime = require_omni_runtime_definition(engine_id)
        supported = {item.mode for item in runtime.operations if item.supported}
        if set(modes) != supported:
            raise OmniPrivateWorkerProtocolError(
                f"public generic Omni schema differs for {engine_id}"
            )
    expected = {
        "groova_music",
        "yue2",
        "ace_step",
        "audio_lab",
        "anygpt",
        "minicpm_o",
        "moss_sfx",
        "moss_tts",
        "nemotron_nano_omni",
        "qwen3_omni",
        "qwen_omni_3b",
        "qwen_omni_7b",
    }
    if set(_OPERATION_SCHEMAS) != expected:
        raise OmniPrivateWorkerProtocolError(
            "public generic Omni engine schema coverage differs"
        )


def generic_omni_public_schema(engine_id: str, mode: str) -> dict[str, Any]:
    rules, operation = _operation_rules(engine_id, mode)
    properties = {name: rules[name].public_schema() for name in sorted(rules)}
    if engine_id == "groova_music":
        labels = {
            "prompt": "Style prompt",
            "lyrics": "Lyrics (leave blank for instrumental)",
            "cot": "Chain-of-thought composition planning",
        }
        for name, rule in properties.items():
            rule["title"] = labels.get(name, name.replace("_", " ").capitalize())
        properties["cot"].update(
            default=True,
            description="Enable GroovaMusic chain-of-thought musical structure planning before 48 kHz stereo synthesis.",
        )
    if engine_id == "yue2":
        labels = {"prompt": "Music style", "lyrics": "Lyrics (leave blank for instrumental)",
            "planning": "Composition method", "abc": "ABC score (optional)",
            "max_duration_s": "Maximum song length (seconds)", "steps": "Audio refinement steps",
            "semantic_prefix_artifact_id": "Continue from saved music tokens", "cfg_scale": "Guidance strength",
            "abc_temperature": "Score variation", "temperature": "Music variation"}
        for name, rule in properties.items():
            rule['title'] = labels.get(name, name.replace('_', ' ').capitalize())
        properties['planning'].update(default='full', description='full: melody and chords; melody: melody only; off: direct generation.')
        properties['steps'].update(default=8, description='Native default: 8. More steps increase refinement time; they do not increase the song length.')
        properties['max_duration_s'].update(default=120, description='An upper bound, not a fixed length. Lyrics and score share the model context; AR reduces the music budget when needed and reports the adjustment. Audio is saved directly as a Media artifact, without the base64 response-size cap.')
    if engine_id in _MOSS_MODEL_PARAMS:
        properties["model_params"].update(
            title="Generation settings", additionalProperties=False,
            properties={name: {
                **rule.public_schema(),
                "title": {"seconds": "Duration (seconds)", "cfg_scale": "Guidance", "sigma_shift": "Noise schedule shift",
                          "max_new_frames": "Maximum audio frames", "codec_chunk_frames": "Decode chunk (frames)",
                          "top_p": "Top P", "top_k": "Top K"}.get(name, name.replace("_", " ").capitalize()),
                "description": ("Sound effects default to seed 0." if name == "seed" and engine_id == "moss_sfx"
                                else _MOSS_PARAMETER_HINTS.get(name, "")),
                **({"x-agent-rocko-expert-only": True} if name in {"voice", "duration_s", "prompt"} else {}),
            }
                        for name, rule in _MOSS_MODEL_PARAMS[engine_id].items()},
            description="Optional settings. Blank fields preserve worker defaults; expert JSON accepts only these listed fields.",
        )
    if mode == "speech":
        properties["response_format"]["description"] = "AR currently returns WAV audio for these engines."
        properties["speed"]["description"] = ("MiniCPM supports normal speed (1) only." if engine_id == "minicpm_o"
                                                 else "0.25 to 4 times normal speed. MOSS applies pitch-preserving FFmpeg retiming.")
    if engine_id == "ace_step" and "batch_size" in properties:
        properties["batch_size"].update(default=1, description="1 to 8 sequential takes on one worker to bound VRAM. Total requested audio must fit the 64 MiB result transport (up to 240 seconds at 48 kHz stereo).")
        if "duration_s" in properties:
            properties["duration_s"].update(
                maximum=240.0,
                description="1 to 240 seconds per generation call (batch_size * duration_s must be <= 240s to fit the 64 MiB WAV transport; use extend mode to build longer tracks).",
            )
    if engine_id == "audio_lab" and mode in {"audio_to_audio", "inpaint"}:
        properties["num_waveforms_per_prompt"].update(default=1, description="This editing mode returns one waveform per request.")
    if engine_id == "ace_step" and mode == "create_sample":
        properties["query"]["description"] = "The loaded ACE language model plans a caption, lyrics and music metadata; this action does not generate audio."
    if engine_id == "ace_step" and mode == "understand":
        properties["audio_codes"]["description"] = "Required real ACE semantic audio codes to analyze; this mode does not accept an audio file directly."
    if engine_id == "audio_lab" and mode == "vae_decode":
        properties["shape"].update(
            items={"type": "integer", "minimum": 1, "maximum": 8_000_000},
            prefixItems=[{"const": 1}],
            description="Optional [1, channels, frames]; positive dimensions, at most 8 million values. Must match the saved tensor. Leave blank to read its shape.",
        )
    return {
        "schema_version": 1,
        "engine_id": engine_id,
        "mode": mode,
        "streaming_supported": operation.stream_route is not None,
        "type": "object",
        "additionalProperties": False,
        "required": sorted(name for name, rule in rules.items() if rule.required),
        "properties": properties,
        "private_base64_accepted": False,
        "private_paths_accepted": False,
    }


def _bounded_json_object(value: Any, field_name: str) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        raise TypeError(f"request.{field_name} must be an object")
    try:
        encoded = json.dumps(
            dict(value),
            ensure_ascii=False,
            allow_nan=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
    except (RecursionError, TypeError, ValueError) as exc:
        raise ValueError(f"request.{field_name} must be finite JSON") from exc
    if len(encoded) > 256 * 1024:
        raise ValueError(f"request.{field_name} exceeds its byte bound")
    forbidden = _find_forbidden_transport_field(value)
    if forbidden is not None:
        raise ValueError(
            f"request.{field_name} contains forbidden transport field {forbidden}"
        )
    return json.loads(encoded)


def _find_forbidden_transport_field(value: Any) -> str | None:
    pending = [value]
    nodes = 0
    while pending:
        current = pending.pop()
        nodes += 1
        if nodes > 20_000:
            raise ValueError("generic Omni JSON exceeds its node bound")
        if isinstance(current, Mapping):
            for key, item in current.items():
                name = str(key).lower()
                if name in _PRIVATE_TRANSPORT_FIELDS:
                    return name
                pending.append(item)
        elif isinstance(current, (list, tuple)):
            pending.extend(current)
    return None


def _validate_scalar(name: str, rule: GenericOmniFieldRule, value: Any) -> Any:
    field_name = f"request.{name}"
    if rule.kind == "boolean":
        if not isinstance(value, bool):
            raise TypeError(f"{field_name} must be boolean")
        return value
    if rule.kind == "integer":
        if isinstance(value, bool) or not isinstance(value, int):
            raise TypeError(f"{field_name} must be an integer")
        if rule.minimum is not None and value < rule.minimum:
            raise ValueError(f"{field_name} is below its minimum")
        if rule.maximum is not None and value > rule.maximum:
            raise ValueError(f"{field_name} exceeds its maximum")
        return value
    if rule.kind == "number":
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise TypeError(f"{field_name} must be a number")
        try:
            number = float(value)
        except OverflowError as exc:
            raise ValueError(f"{field_name} must be finite") from exc
        if not math.isfinite(number):
            raise ValueError(f"{field_name} must be finite")
        if rule.minimum is not None and number < rule.minimum:
            raise ValueError(f"{field_name} is below its minimum")
        if rule.maximum is not None and number > rule.maximum:
            raise ValueError(f"{field_name} exceeds its maximum")
        return value
    if rule.kind == "string":
        if not isinstance(value, str):
            raise TypeError(f"{field_name} must be text")
        if rule.required and not value.strip():
            raise ValueError(f"{field_name} must be nonempty text")
        try:
            encoded = value.encode("utf-8")
        except UnicodeEncodeError as exc:
            raise ValueError(f"{field_name} is not valid Unicode") from exc
        if rule.max_chars is not None and len(value) > rule.max_chars:
            raise ValueError(f"{field_name} exceeds its character bound")
        if rule.min_chars is not None and len(value) < rule.min_chars:
            raise ValueError(f"{field_name} is below its character minimum")
        if len(encoded) > 512 * 1024:
            raise ValueError(f"{field_name} exceeds its byte bound")
        if rule.enum and value not in rule.enum:
            raise ValueError(f"{field_name} is not a supported value")
        return value
    if rule.kind == "json_object":
        return _bounded_json_object(value, name)
    if rule.kind in {"integer_list", "number_list", "string_list"}:
        if isinstance(value, (str, bytes, bytearray)) or not isinstance(
            value, Sequence
        ):
            raise TypeError(f"{field_name} must be an array")
        items = list(value)
        if rule.min_items is not None and len(items) < rule.min_items:
            raise ValueError(f"{field_name} has too few items")
        if rule.max_items is not None and len(items) > rule.max_items:
            raise ValueError(f"{field_name} has too many items")
        normalized = []
        item_kind = rule.kind.removesuffix("_list")
        item_rule = GenericOmniFieldRule(
            item_kind,
            minimum=0 if item_kind == "integer" else None,
            maximum=2**31 - 1 if item_kind == "integer" else None,
            max_chars=256 if item_kind == "string" else None,
        )
        for index, item in enumerate(items):
            normalized.append(_validate_scalar(f"{name}[{index}]", item_rule, item))
        return normalized
    raise TypeError(f"{field_name} must be an artifact identity")


def _verify_input_artifact(
    artifact_store: ProductArtifactStore,
    artifact_id: Any,
    rule: GenericOmniFieldRule,
) -> ProductArtifactManifest:
    if not isinstance(artifact_id, str) or _ARTIFACT_ID.fullmatch(artifact_id) is None:
        raise ValueError("generic Omni artifact identity is invalid")
    try:
        manifest = artifact_store.verify(artifact_id)
    except KeyError:
        raise ValueError("generic Omni input artifact was not found") from None
    if manifest.size_bytes > MAX_GENERIC_OMNI_INPUT_ARTIFACT_BYTES:
        raise ValueError("generic Omni input artifact exceeds its byte bound")
    if not any(
        manifest.media_type == prefix.rstrip("/")
        or manifest.media_type.startswith(prefix)
        for prefix in rule.media_prefixes
    ):
        raise ValueError("generic Omni input artifact media type is incompatible")
    return manifest


def prepare_generic_omni_invocation(
    *,
    engine_id: str,
    mode: str,
    request: Mapping[str, Any],
    artifact_store: ProductArtifactStore,
    materialize_artifacts: bool,
    cancel_check: Callable[[], bool] | None = None,
) -> PreparedGenericOmniInvocation:
    """Validate one public request and optionally materialize private base64."""

    if not isinstance(artifact_store, ProductArtifactStore):
        raise TypeError("artifact_store must be ProductArtifactStore")
    if not isinstance(request, Mapping):
        raise TypeError("request must be an object")
    if not isinstance(materialize_artifacts, bool):
        raise TypeError("materialize_artifacts must be boolean")
    if cancel_check is not None and not callable(cancel_check):
        raise TypeError("cancel_check must be callable or null")
    rules, _operation = _operation_rules(engine_id, mode)
    unexpected = sorted(set(request) - set(rules))
    if unexpected:
        raise ValueError(f"generic Omni request field is unsupported: {unexpected[0]}")
    missing = [
        name
        for name, rule in rules.items()
        if rule.required and request.get(name) in (None, "", [], {})
    ]
    if missing:
        raise ValueError(f"generic Omni request requires field {missing[0]}")

    worker_payload: dict[str, Any] = {}
    input_artifact_ids: list[str] = []
    projected_binary_json_bytes = 0
    for name, value in request.items():
        rule = rules[name]
        if value is None and not rule.required:
            continue
        if rule.kind != "artifact":
            worker_payload[name] = _validate_scalar(name, rule, value)
            if name == "model_params" and engine_id in _MOSS_MODEL_PARAMS:
                inner_rules = _MOSS_MODEL_PARAMS[engine_id]
                supplied = worker_payload[name]
                unsupported = sorted(set(supplied) - set(inner_rules))
                if unsupported:
                    raise ValueError(f"request.model_params.{unsupported[0]} is unsupported")
                if engine_id == "moss_sfx" and supplied.get("seconds") is not None and supplied.get("duration_s") is not None:
                    raise ValueError("Use model_params.seconds or duration_s, not both")
                worker_payload[name] = {key: _validate_scalar(f"model_params.{key}", inner_rules[key], item)
                                        for key, item in supplied.items() if item is not None}
            if engine_id == "audio_lab" and mode == "vae_decode" and name == "shape":
                shape = worker_payload[name]
                if shape[0] != 1 or min(shape) < 1 or math.prod(shape) > 8_000_000:
                    raise ValueError("request.shape requires [1, channels, frames] within 8 million values")
            continue
        manifest = _verify_input_artifact(artifact_store, value, rule)
        input_artifact_ids.append(manifest.artifact_id)
        projected_binary_json_bytes += 4 * ((manifest.size_bytes + 2) // 3)
        if projected_binary_json_bytes > MAX_OMNI_WORKER_REQUEST_BYTES - 1024 * 1024:
            raise ValueError(
                "generic Omni input artifacts exceed the private request bound"
            )
        if materialize_artifacts:
            if cancel_check is not None and cancel_check():
                raise ProductArtifactCancellationError(
                    "generic Omni input transfer was cancelled"
                )
            content = b"".join(
                artifact_store.iter_verified_range(manifest, cancel_check=cancel_check)
            )
            if engine_id == 'yue2' and name == 'semantic_prefix_artifact_id':
                from .yue2_native import MAX_SEMANTIC_FRAMES
                tokens = json.loads(content)
                if (not isinstance(tokens, list) or not 1 <= len(tokens) <= MAX_SEMANTIC_FRAMES
                        or any(type(token) is not int or not 0 <= token < 32768 for token in tokens)):
                    raise ValueError('Saved YuE2 music tokens are invalid')
                worker_payload['semantic_prefix_json'] = json.dumps(tokens, separators=(',', ':'))
            else:
                worker_payload[rule.worker_field or name] = base64.b64encode(content).decode('ascii')

    if materialize_artifacts:
        if engine_id == 'groova_music':
            from .groova_music_worker import validate_request as validate_groova_request
            validate_groova_request(dict(worker_payload))
        if engine_id == 'yue2':
            from .yue2_native import validate_request
            checked = dict(worker_payload)
            if 'semantic_prefix_json' in checked:
                checked['semantic_prefix'] = json.loads(checked.pop('semantic_prefix_json'))
            value = validate_request(checked)
            if mode == 'plan' and (value['abc'].strip() or value['planning'] == 'off'):
                raise ValueError('Plan first requires melody/full planning without a supplied score')
        try:
            encoded = json.dumps(
                worker_payload,
                ensure_ascii=False,
                allow_nan=False,
                sort_keys=True,
                separators=(",", ":"),
            ).encode("utf-8")
        except (RecursionError, TypeError, ValueError) as exc:
            raise ValueError("generic Omni worker request must be finite JSON") from exc
        if len(encoded) > MAX_OMNI_WORKER_REQUEST_BYTES:
            raise ValueError("generic Omni worker request exceeds its byte bound")
    if engine_id == "ace_step" and "batch_size" in rules:
        # PCM16 stereo WAV at the largest built-in sample rate plus base64 and
        # JSON headroom. Reject before inference, never after an expensive run.
        count = worker_payload.get("batch_size", 1)
        duration = worker_payload.get("duration_s", 60.0)
        if count * duration > 240:
            raise ValueError("ACE output exceeds the bounded result transport; use at most 240 total seconds across the batch")
        if worker_payload.get("reference_sample_rate") is not None and not request.get("reference_audio_artifact_id"):
            raise ValueError("reference_sample_rate requires reference_audio_artifact_id")
    if engine_id == "ace_step" and mode == "train_lora":
        adapter_name = str(worker_payload.get("adapter_name") or "")
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{1,63}", adapter_name) or ".." in adapter_name:
            raise ValueError("adapter_name must be 2..64 safe identifier characters without path separators or '..'")
    if engine_id == "audio_lab":
        has_control_audio = bool(request.get("control_audio_artifact_id"))
        if not has_control_audio and any(
            worker_payload.get(field) is not None
            for field in ("control_sample_rate", "control_type", "control_strength")
        ):
            raise ValueError("control_sample_rate, control_type, and control_strength require control_audio_artifact_id")
    return PreparedGenericOmniInvocation(
        engine_id=engine_id,
        mode=mode,
        worker_payload=worker_payload,
        input_artifact_ids=tuple(input_artifact_ids),
    )


def _decode_private_base64(value: Any, *, kind: str) -> bytes:
    if not isinstance(value, str) or not value:
        raise OmniPrivateWorkerProtocolError(
            f"generic Omni {kind} output is not nonempty base64 text"
        )
    if value.startswith("data:"):
        raise OmniPrivateWorkerProtocolError(
            f"generic Omni {kind} output returned an unexpected data URL"
        )
    try:
        content = base64.b64decode(value, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise OmniPrivateWorkerProtocolError(
            f"generic Omni {kind} output is invalid base64"
        ) from exc
    if not content:
        raise OmniPrivateWorkerProtocolError(f"generic Omni {kind} output is empty")
    if len(content) > MAX_GENERIC_OMNI_OUTPUT_ARTIFACT_BYTES:
        raise OmniPrivateWorkerProtocolError(
            f"generic Omni {kind} output exceeds its artifact byte bound"
        )
    return content


def _public_manifest(manifest: ProductArtifactManifest) -> dict[str, Any]:
    value = manifest.as_dict()
    value.pop("relative_path", None)
    return value


def _wav_shape_metadata(content: bytes | Path) -> dict[str, int | float]:
    """Verify complete nonempty PCM; file validity is not perceptual approval."""
    try:
        total = content.stat().st_size if isinstance(content, Path) else len(content)
        with (content.open('rb') if isinstance(content, Path) else io.BytesIO(content)) as raw:
            header = raw.read(12)
            if len(header) < 12 or header[:4] != b'RIFF' or header[8:12] != b'WAVE':
                raise ValueError('not RIFF/WAVE')
            if struct.unpack_from('<I', header, 4)[0] + 8 != total:
                raise ValueError('RIFF size differs from available bytes')
            offset, data_sizes = 12, []
            while offset < total:
                raw.seek(offset)
                header = raw.read(8)
                if len(header) != 8:
                    raise ValueError('truncated chunk header')
                size = struct.unpack_from('<I', header, 4)[0]
                end = offset + 8 + size
                if end > total:
                    raise ValueError('truncated chunk payload')
                if header[:4] == b'data':
                    data_sizes.append(size)
                offset = end + (size % 2 if end < total else 0)
        with wave.open(str(content) if isinstance(content, Path) else io.BytesIO(content), 'rb') as stream:
            channels = stream.getnchannels()
            sample_rate_hz = stream.getframerate()
            sample_width_bytes = stream.getsampwidth()
            frame_count = stream.getnframes()
            frame_bytes = channels * sample_width_bytes
            if (stream.getcomptype() != 'NONE' or channels <= 0 or sample_rate_hz <= 0
                    or sample_width_bytes <= 0 or frame_count <= 0
                    or data_sizes != [frame_count * frame_bytes]):
                raise ValueError('unsupported or misaligned PCM shape')
            remaining = frame_count
            while remaining:
                count = min(remaining, 65536)
                if len(stream.readframes(count)) != count * frame_bytes:
                    raise ValueError('declared PCM frames are missing')
                remaining -= count
    except (EOFError, OSError, ValueError, struct.error, wave.Error) as exc:
        raise OmniPrivateWorkerProtocolError('generic Omni audio output has invalid or incomplete WAVE PCM') from exc
    duration_seconds = frame_count / sample_rate_hz
    if not math.isfinite(duration_seconds):
        raise OmniPrivateWorkerProtocolError('generic Omni audio output has an invalid WAVE duration')
    return {'duration_seconds': duration_seconds, 'channels': channels,
        'sample_rate_hz': sample_rate_hz, 'sample_width_bytes': sample_width_bytes}


def import_generic_omni_result(
    *,
    artifact_store: ProductArtifactStore,
    private_result: Mapping[str, Any],
    operation_id: str,
    job_id: str,
    engine_id: str,
    worker_id: str,
    mode: str,
    input_artifact_ids: Sequence[str],
    created_at_ns: int,
    output_reference_start: int = 1,
    managed_result_root: Path | None = None,
) -> dict[str, Any]:
    """Import recognized private binary fields and return a path-free result."""

    if not isinstance(artifact_store, ProductArtifactStore):
        raise TypeError("artifact_store must be ProductArtifactStore")
    if not isinstance(private_result, Mapping):
        raise OmniPrivateWorkerProtocolError(
            "generic Omni worker result must be an object"
        )
    if (
        isinstance(output_reference_start, bool)
        or not isinstance(output_reference_start, int)
        or not 1 <= output_reference_start <= MAX_GENERIC_OMNI_OUTPUT_ARTIFACTS
    ):
        raise ValueError("generic Omni output reference start is invalid")
    parents = tuple(dict.fromkeys(str(item) for item in input_artifact_ids))
    imported: list[ProductArtifactManifest] = []
    references: list[ProductArtifactReference] = []
    input_references: list[ProductArtifactReference] = []
    technical_facts: dict[str, dict[str, Any]] = {}
    artifact_by_id: dict[str, ProductArtifactManifest] = {}

    staged = []
    publication_artifacts = []
    publication_references = []

    def install(content: bytes, *, media_type: str, kind: str) -> str:
        if output_reference_start + len(staged) > MAX_GENERIC_OMNI_OUTPUT_ARTIFACTS:
            raise OmniPrivateWorkerProtocolError('generic Omni output artifact count exceeds its bound')
        metadata = {'artifact_kind': kind, 'technical_validation': 'bounded_private_base64_decoded'}
        if media_type == 'audio/wav':
            metadata.update(_wav_shape_metadata(content))
            metadata['technical_validation'] = 'wave_header_parsed'
        artifact_id = 'sha256:' + hashlib.sha256(content).hexdigest()
        staged.append((content, media_type, kind, metadata, artifact_id))
        technical_facts[artifact_id] = metadata
        return artifact_id

    def publish(index, output):
        content, media_type, kind, metadata, artifact_id = output
        previous = artifact_store.get(artifact_id)
        publication_artifacts.append((artifact_id, previous))
        if previous is None:
            try:
                put = artifact_store.put_file if isinstance(content, Path) else artifact_store.put_bytes
                file_checks = ({'expected_sha256': artifact_id[7:], 'expected_size_bytes': content.stat().st_size}
                               if isinstance(content, Path) else {})
                manifest = put(content, media_type=media_type,
                    producer=f'agent-rocko.omni.{engine_id}', operation_id=operation_id,
                    job_id='omni:' + job_id, parent_artifact_ids=parents,
                    provenance={'engine_id': engine_id, 'worker_id': worker_id, 'mode': mode},
                    metadata=metadata, created_at_ns=created_at_ns, **file_checks)
            except ProductArtifactConflict:
                # Another publication may have won the same content identity.
                previous = artifact_store.get(artifact_id)
                if previous is None:
                    raise
                publication_artifacts[-1] = (artifact_id, previous)
        if previous is not None:
            manifest = artifact_store.verify(artifact_id)
            if (manifest.size_bytes != (content.stat().st_size if isinstance(content, Path) else len(content))
                    or not same_verified_media_type(manifest.media_type, media_type)):
                raise OmniPrivateWorkerProtocolError('Existing Omni artifact metadata is incompatible')
            # First provenance stays immutable. This operation's inputs are
            # separately retained below, including unchanged-input outputs.
        reference = ProductArtifactReference(reference_id=f'omni:{operation_id}:output:{index}',
            artifact_id=artifact_id, owner_kind='operation', owner_id=operation_id,
            purpose=f'omni-{kind}', created_at_ns=created_at_ns, retain_until_ns=None)
        prior_reference = artifact_store.get_reference(reference.reference_id)
        publication_references.append((reference, prior_reference))
        reference, _created = artifact_store.ensure_reference(reference)
        references.append(reference)
        if manifest.artifact_id not in artifact_by_id:
            artifact_by_id[manifest.artifact_id] = manifest
            imported.append(manifest)

    def rollback():
        # Check exact immutable identities even if a write committed and its
        # response was lost. Never remove a reference that existed on entry.
        for reference, previous in reversed(publication_references):
            if previous is None and artifact_store.get_reference(reference.reference_id) == reference:
                artifact_store.remove_reference(reference.reference_id, expected_artifact_id=reference.artifact_id)
        for artifact_id, previous in reversed(publication_artifacts):
            manifest = artifact_store.get(artifact_id)
            if (previous is None and manifest is not None and manifest.operation_id == operation_id
                    and manifest.job_id == 'omni:' + job_id and manifest.created_at_ns == created_at_ns
                    and manifest.producer == f'agent-rocko.omni.{engine_id}'
                    and not artifact_store.references(artifact_id)):
                artifact_store.delete(artifact_id, confirmation='delete:' + artifact_id)

    def scrub(value: Any, *, metadata: bool = False) -> Any:
        if isinstance(value, Mapping):
            result: dict[str, Any] = {}
            for raw_key, item in value.items():
                key = str(raw_key)
                lowered = key.lower()
                if lowered in _PRIVATE_TRANSPORT_FIELDS:
                    continue
                if lowered == "request" or (
                    metadata
                    and lowered
                    in {
                        "input",
                        "input_text",
                        "lyrics",
                        "prompt",
                        "source_lyrics",
                        "source_prompt",
                    }
                ):
                    continue
                if lowered in {"detail", "error", "exception", "traceback"}:
                    result[key] = None if item is None else "private worker reported an inference error"
                    continue
                if lowered == 'audio_file_receipt':
                    if engine_id not in {'yue2', 'groova_music'} or managed_result_root is None or 'audio_artifact_id' in value:
                        raise OmniPrivateWorkerProtocolError('Unowned file output or colliding audio result')
                    from .yue2_result_files import verified_file
                    path = verified_file(managed_result_root, worker_id, job_id, item)
                    facts = {**_wav_shape_metadata(path), 'artifact_kind': 'generated_audio',
                             'technical_validation': 'owned_file_sha256_and_wave_validated'}
                    artifact_id = 'sha256:' + item['sha256']
                    if output_reference_start + len(staged) > MAX_GENERIC_OMNI_OUTPUT_ARTIFACTS:
                        raise OmniPrivateWorkerProtocolError('generic Omni output artifact count exceeds its bound')
                    staged.append((path, 'audio/wav', 'generated_audio', facts, artifact_id))
                    technical_facts[artifact_id] = facts
                    result['audio_artifact_id'] = artifact_id
                    continue
                if engine_id == 'yue2' and lowered in {'score', 'semantic_tokens_json'}:
                    if not isinstance(item, str) or len(item.encode('utf-8')) > 256 * 1024:
                        raise OmniPrivateWorkerProtocolError('YuE2 score or tokens exceed their bound')
                    if lowered == 'score':
                        result['score_artifact_id'] = install(item.encode('utf-8'),
                            media_type='text/vnd.abc', kind='generated_score')
                    else:
                        from .yue2_native import MAX_SEMANTIC_FRAMES
                        tokens = json.loads(item)
                        if (not isinstance(tokens, list) or len(tokens) > MAX_SEMANTIC_FRAMES
                                or any(type(token) is not int or not 0 <= token < 32768 for token in tokens)):
                            raise OmniPrivateWorkerProtocolError('YuE2 returned invalid music tokens')
                        result['semantic_tokens_artifact_id'] = install(
                            json.dumps(tokens, separators=(',', ':')).encode(),
                            media_type='application/json', kind='music_tokens')
                    continue
                if lowered == "audio_base64":
                    content = _decode_private_base64(item, kind="audio")
                    if not (
                        len(content) >= 12
                        and content.startswith(b"RIFF")
                        and content[8:12] == b"WAVE"
                    ):
                        raise OmniPrivateWorkerProtocolError(
                            "generic Omni audio output is not RIFF/WAVE"
                        )
                    if "audio_artifact_id" in value:
                        raise OmniPrivateWorkerProtocolError(
                            "generic Omni audio artifact field collides"
                        )
                    result["audio_artifact_id"] = install(
                        content, media_type="audio/wav", kind="generated_audio"
                    )
                    continue
                if lowered == "latent_base64":
                    content = _decode_private_base64(item, kind="latent")
                    if "latent_artifact_id" in value:
                        raise OmniPrivateWorkerProtocolError(
                            "generic Omni latent artifact field collides"
                        )
                    result["latent_artifact_id"] = install(
                        content,
                        media_type="application/x-pytorch-tensor",
                        kind="generated_latent",
                    )
                    continue
                if lowered.endswith("_base64"):
                    raise OmniPrivateWorkerProtocolError(
                        f"generic Omni output contains unsupported binary field {key}"
                    )
                result[key] = scrub(item, metadata=metadata or lowered == "metadata")
            return result
        if isinstance(value, (list, tuple)):
            if len(value) > 4_096:
                raise OmniPrivateWorkerProtocolError(
                    "generic Omni output array exceeds its bound"
                )
            return [scrub(item, metadata=metadata) for item in value]
        return value

    public_output = scrub(private_result)
    try:
        encoded_output = json.dumps(public_output, ensure_ascii=False, allow_nan=False,
            sort_keys=True, separators=(',', ':')).encode('utf-8')
    except (RecursionError, TypeError, ValueError) as exc:
        raise OmniPrivateWorkerProtocolError('generic Omni public result is not finite JSON') from exc
    if len(encoded_output) > MAX_GENERIC_OMNI_PUBLIC_RESULT_BYTES:
        raise OmniPrivateWorkerProtocolError('generic Omni public result exceeds its byte bound')
    try:
        # Retain this operation's own lineage even when output bytes already
        # belong to a different producer. Never rewrite the first manifest.
        for index, artifact_id in enumerate(parents, 1):
            artifact_store.verify(artifact_id)
            reference = ProductArtifactReference(
                reference_id=f'omni:{operation_id}:input:{index}', artifact_id=artifact_id,
                owner_kind='operation', owner_id=operation_id, purpose='omni-input',
                created_at_ns=created_at_ns, retain_until_ns=None)
            prior = artifact_store.get_reference(reference.reference_id)
            publication_references.append((reference, prior))
            reference, _created = artifact_store.ensure_reference(reference)
            input_references.append(reference)
        for index, output in enumerate(staged, output_reference_start):
            publish(index, output)
        value = {
            "schema_version": 1,
            "operation_id": operation_id,
            "engine_id": engine_id,
            "worker_id": worker_id,
            "mode": mode,
            "job_id": job_id,
            "artifacts": [_public_manifest(item) for item in imported],
            "artifact_references": [item.as_dict() for item in references],
            "input_artifact_references": [item.as_dict() for item in input_references],
            "artifact_technical_facts": technical_facts,
            "output": public_output,
            "private_fields_redacted": True,
            "weighted_runtime_qualified": False,
        }
        try:
            encoded = json.dumps(
                value,
                ensure_ascii=False,
                allow_nan=False,
                sort_keys=True,
                separators=(",", ":"),
            ).encode("utf-8")
        except (RecursionError, TypeError, ValueError) as exc:
            raise OmniPrivateWorkerProtocolError(
                "generic Omni public result is not finite JSON"
            ) from exc
        if len(encoded) > MAX_GENERIC_OMNI_PUBLIC_RESULT_BYTES:
            raise OmniPrivateWorkerProtocolError(
                "generic Omni public result exceeds its byte bound"
            )
        return value
    except Exception:
        rollback()
        raise


__all__ = [
    "PreparedAudioLabRankedRequest",
    "GenericOmniFieldRule",
    "MAX_GENERIC_OMNI_INPUT_ARTIFACT_BYTES",
    "MAX_GENERIC_OMNI_OUTPUT_ARTIFACTS",
    "MAX_GENERIC_OMNI_OUTPUT_ARTIFACT_BYTES",
    "MAX_GENERIC_OMNI_PUBLIC_RESULT_BYTES",
    "PreparedGenericOmniInvocation",
    "audio_lab_ranked_public_schema",
    "generic_omni_public_schema",
    "import_generic_omni_result",
    "prepare_generic_omni_invocation",
    "prepare_audio_lab_ranked_request",
    "validate_generic_omni_schema_coverage",
]
